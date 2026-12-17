import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@src/features/auth/authStore";
import { mergeActivityLog, useAppStore, type PageLogEntry } from "@src/shared/store/appStore";
import { makeBaseSnapshot, makeSession, makeWatchSession } from "@tests/support/fixtures";

const initialApp = useAppStore.getState();
const initialAuth = useAuthStore.getState();

const texts = () => useAppStore.getState().pageLog.map((e) => [e.level, e.text, e.who]);
const json = (body: unknown, status = 200) => Response.json(body, { status });
const error = (status: number, code: string, extra: Record<string, string> = {}) =>
  json({ code, object: "登录", problem: "p", next_step: "n", ...extra }, status);

beforeEach(() => {
  window.localStorage.clear();
  useAppStore.setState(initialApp, true);
  useAuthStore.setState(initialAuth, true);
});
afterEach(() => {
  useAppStore.setState(initialApp, true);
  useAuthStore.setState(initialAuth, true);
});

function signIn(session = makeSession()) {
  useAuthStore.getState().adopt(session);
  return session;
}

describe("restore on page load", () => {
  it("enters with a valid saved session and logs it", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(makeSession())));
    await useAuthStore.getState().restore();
    expect(useAuthStore.getState()).toMatchObject({ status: "authenticated", leaveReason: null });
    expect(texts()).toEqual([["info", "已恢复登录 admin.", "账号"]]);
    expect(window.localStorage.getItem("rp_app_last_account")).toBe("admin");
  });

  it("asks the backend once even when called again meanwhile", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(makeSession()));
    vi.stubGlobal("fetch", fetchMock);
    await Promise.all([useAuthStore.getState().restore(), useAuthStore.getState().restore()]);
    await useAuthStore.getState().restore();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows no notice to a browser that never logged in", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(error(401, "AUTH_REQUIRED")));
    await useAuthStore.getState().restore();
    expect(useAuthStore.getState()).toMatchObject({ status: "anonymous", leaveReason: null });
  });

  it("reads a lost cookie past the remembered expiry as expired, and forgets that expiry", async () => {
    window.localStorage.setItem("rp_app_session_expires_at", new Date(Date.now() - 1000).toISOString());
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(error(401, "AUTH_REQUIRED")));
    await useAuthStore.getState().restore();
    expect(useAuthStore.getState().leaveReason).toBe("expired");
    expect(window.localStorage.getItem("rp_app_session_expires_at")).toBeNull();
  });

  it("keeps a kicked notice and reports an unreachable backend", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(error(401, "AUTH_SESSION_KICKED")));
    await useAuthStore.getState().restore();
    expect(useAuthStore.getState().leaveReason).toBe("kicked");

    useAuthStore.setState(initialAuth, true);
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await useAuthStore.getState().restore();
    expect(useAuthStore.getState()).toMatchObject({ status: "anonymous", leaveReason: "unavailable" });
  });
});

describe("session pushes", () => {
  it("logs takeover and release, and ignores another session's view", () => {
    signIn();
    const { applySession } = useAuthStore.getState();
    applySession(makeWatchSession());
    applySession(makeWatchSession({ account_free: true, occupied_by: null, release_reason: "kicked" }));
    applySession(makeSession({ session_id: "ses_other", mode: "watch" }));
    expect(texts().map(([level, text]) => [level, text])).toEqual([
      ["info", "账号 admin 在另一处已被服务端下线. 可点「在此处操作」开始操作."],
      ["warn", "账号 admin 已在另一处开始操作 (192.168.1.23). 本处转为只读观看."],
      ["ok", "已登录 admin."],
    ]);
    expect(useAuthStore.getState().session?.account_free).toBe(true);
  });

  it("warns once ten minutes before expiry", () => {
    vi.useFakeTimers();
    try {
      signIn(makeSession({ expires_at: new Date(Date.now() + 15 * 60_000).toISOString() }));
      vi.advanceTimersByTime(4 * 60_000);
      expect(texts()).toHaveLength(1);
      vi.advanceTimersByTime(2 * 60_000);
      expect(texts()[0][1]).toMatch(/^登录将在 10 分钟后 \(\d\d:\d\d\) 到期/);
      vi.advanceTimersByTime(60 * 60_000);
      expect(texts()).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("occupy", () => {
  it("takes the seat and logs it once (the push of the same change stays silent)", async () => {
    const watch = signIn(makeWatchSession({ account_free: true, occupied_by: null, release_reason: "logout" }));
    let reply!: (r: Response) => void;
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise<Response>((r) => { reply = r; })));
    const pending = useAuthStore.getState().occupy();
    expect(useAuthStore.getState().occupying).toBe(true);
    useAuthStore.getState().applySession(makeSession({ session_id: watch.session_id }));
    reply(json(makeSession({ session_id: watch.session_id })));
    await pending;
    expect(useAuthStore.getState()).toMatchObject({ occupying: false, session: { mode: "active" } });
    expect(texts()[0]).toEqual(["ok", "已在此处获得账号 admin 的操作权.", "账号"]);
    expect(texts()).toHaveLength(2);
  });

  it("logs a lost race with the backend's wording", async () => {
    signIn(makeWatchSession({ account_free: true }));
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(error(409, "ACCOUNT_IN_USE", {
      object: "账号 admin", problem: "已被另一处占用 (192.168.1.40).", next_step: "请等待对方退出后重试.",
    })));
    await useAuthStore.getState().occupy();
    expect(texts()[0]).toEqual(["error", "账号 admin 已被另一处占用 (192.168.1.40). 请等待对方退出后重试.", "账号"]);
    expect(useAuthStore.getState().session?.mode).toBe("watch");
  });
});

describe("leaving", () => {
  it("logs out once and lands on the login page with the logout notice", async () => {
    signIn();
    useAppStore.setState({ snapshot: makeBaseSnapshot() });
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const first = useAuthStore.getState().logout();
    void useAuthStore.getState().logout();
    expect(useAuthStore.getState().loggingOut).toBe(true);
    await first;
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(useAuthStore.getState()).toMatchObject({ status: "anonymous", session: null, leaveReason: "logout" });
    expect(useAppStore.getState()).toMatchObject({ snapshot: null, pageLog: [] });
  });

  it("reads the stream closing on our own logout as the logout", () => {
    signIn();
    useAuthStore.setState({ loggingOut: true });
    useAuthStore.getState().leaveFor("AUTH_REQUIRED");
    expect(useAuthStore.getState().leaveReason).toBe("logout");
  });

  it("keeps the session and explains a failed logout", async () => {
    signIn();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await useAuthStore.getState().logout();
    expect(useAuthStore.getState()).toMatchObject({ status: "authenticated", loggingOut: false });
    expect(texts()[0][0]).toBe("error");
  });

  it("leaves on any 401 with the matching reason", async () => {
    signIn();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(error(401, "AUTH_SESSION_KICKED")));
    await useAppStore.getState().sendCommand("follow");
    expect(useAuthStore.getState()).toMatchObject({ status: "anonymous", leaveReason: "kicked" });
    expect(useAppStore.getState().pageLog).toEqual([]);
  });

  it("does not echo read-only rejections into the shared log", async () => {
    signIn(makeWatchSession());
    const fetchMock = vi.fn().mockResolvedValue(error(403, "ACCOUNT_WATCH_ONLY"));
    vi.stubGlobal("fetch", fetchMock);
    await expect(useAppStore.getState().sendCommand("follow")).resolves.toMatchObject({ ok: false });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("mergeActivityLog", () => {
  const backend = [3, 2, 1].map((id) => ({ id, time: `10:00:0${id}`, who: "系统", text: `b${id}`, level: "info" as const }));
  const page = (seq: number, anchor: number | null): PageLogEntry => ({
    seq, anchor, time: "10:00:00", who: "账号", text: `p${seq}`, level: "info",
  });

  it("slots page entries just above the newest backend entry they saw", () => {
    const rows = mergeActivityLog(backend, [page(3, null), page(2, 3), page(1, 1)]);
    expect(rows.map((r) => r.text)).toEqual(["p3", "p2", "b3", "b2", "p1", "b1"]);
    expect(new Set(rows.map((r) => r.key)).size).toBe(rows.length);
  });

  it("keeps page entries older than all backend entries at the bottom", () => {
    expect(mergeActivityLog(backend, [page(1, 0)]).map((r) => r.text)).toEqual(["b3", "b2", "b1", "p1"]);
    expect(mergeActivityLog([], [page(2, 5), page(1, null)]).map((r) => r.text)).toEqual(["p2", "p1"]);
  });

  it("anchors entries written before the first snapshot once it arrives", () => {
    useAppStore.getState().appendPageLog("ok", "early", "账号");
    expect(useAppStore.getState().pageLog[0].anchor).toBeNull();
    vi.stubGlobal("WebSocket", class { close() {} });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(makeBaseSnapshot())));
    const dispose = useAppStore.getState().connect();
    return vi.waitFor(() => expect(useAppStore.getState().pageLog[0].anchor).toBe(1)).finally(dispose);
  });
});
