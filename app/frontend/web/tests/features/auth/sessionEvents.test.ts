import { describe, expect, it } from "vitest";
import { clockTime, dayTime, formatDuration, placeLine, presenceText } from "@src/features/auth/format";
import {
  describeTransitions,
  enteredLine,
  expiryLine,
  leaveReasonFor,
} from "@src/features/auth/sessionEvents";
import { makeSession, makeWatchSession } from "@tests/support/fixtures";

const at = (h: number, m: number, day = 16) => new Date(2026, 11, day, h, m).toISOString();
const place = (session_id: string, ip: string) => ({
  session_id, ip, agent: "Edge · Windows", created_at: at(9, 0), online: true, last_seen_at: at(9, 0),
});

describe("format", () => {
  it.each([
    [300, "5 分钟"], [60, "1 分钟"], [45, "45 秒"], [135, "2 分 15 秒"], [0, "0 秒"], [0.3, "0 秒"],
  ])("formats %s s as %s", (seconds, text) => expect(formatDuration(seconds)).toBe(text));

  it("names the day relative to now", () => {
    const now = new Date(2026, 11, 16, 12, 0).getTime();
    expect(dayTime(at(13, 40), now)).toBe("今天 13:40");
    expect(dayTime(at(1, 5, 17), now)).toBe("明天 01:05");
    expect(dayTime(at(23, 59, 15), now)).toBe("昨天 23:59");
    expect(dayTime(at(8, 0, 2), now)).toBe("12月2日 08:00");
    expect(clockTime(at(7, 3))).toBe("07:03");
  });

  it("describes another place and its presence", () => {
    expect(placeLine({ ip: "192.168.1.23", agent: "Chrome · Windows" })).toBe("192.168.1.23 · Chrome · Windows");
    expect(placeLine({ ip: "", agent: "Chrome · Windows" })).toBe("Chrome · Windows");
    const now = Date.parse(at(10, 2)) + 15_000;
    expect(presenceText({ online: true, last_seen_at: at(9, 0) }, now)).toBe("在线");
    expect(presenceText({ online: false, last_seen_at: at(10, 0) }, now)).toBe("离线 2 分 15 秒");
  });
});

describe("session log lines", () => {
  it("announces entering by login or restore, read-only entries as warnings", () => {
    expect(enteredLine(makeSession(), "login")).toEqual(["ok", "已登录 admin."]);
    expect(enteredLine(makeSession(), "restore")).toEqual(["info", "已恢复登录 admin."]);
    expect(enteredLine(makeWatchSession(), "login")).toEqual([
      "warn", "账号 admin 已在另一处登录 (192.168.1.23). 本处为只读观看.",
    ]);
    expect(enteredLine(makeWatchSession(), "restore")).toEqual(["warn", "本处为只读观看: 账号 admin 已在另一处操作."]);
  });

  it("describes offline and free seats accurately when entering", () => {
    const offline = makeWatchSession();
    offline.occupied_by!.online = false;
    expect(enteredLine(offline, "login")).toEqual([
      "warn", "账号 admin 的此前会话已离线，操作权暂时保留。本处为只读观看。",
    ]);
    expect(enteredLine(offline, "restore")[1]).not.toContain("已在另一处");
    const free = makeWatchSession({ account_free: true, occupied_by: null });
    expect(enteredLine(free, "login")).toEqual([
      "info", "账号 admin 的操作权已释放。可点「在此处操作」开始操作。",
    ]);
  });

  it("reports being taken over and getting the seat back", () => {
    expect(describeTransitions(makeSession(), makeWatchSession())).toEqual([
      ["warn", "账号 admin 已在另一处开始操作 (192.168.1.23). 本处转为只读观看."],
    ]);
    expect(describeTransitions(makeWatchSession(), makeSession())).toEqual([["ok", "已恢复账号 admin 的操作权."]]);
  });

  it.each([
    ["logout", "已退出或离线"], ["offline", "已退出或离线"], ["expired", "已退出或离线"], ["kicked", "已被服务端下线"],
  ] as const)("tells a watcher the seat was released (%s)", (reason, how) => {
    const freed = makeWatchSession({ account_free: true, occupied_by: null, release_reason: reason });
    expect(describeTransitions(makeWatchSession(), freed)).toEqual([
      ["info", `账号 admin 在另一处${how}. 可点「在此处操作」开始操作.`],
    ]);
    expect(describeTransitions(freed, { ...freed })).toEqual([]);
  });

  it("tells the operator about each new read-only place once", () => {
    const one = makeSession({ others: [place("ses_b", "192.168.1.30")] });
    const two = makeSession({ others: [place("ses_b", "192.168.1.30"), place("ses_c", "192.168.1.40")] });
    expect(describeTransitions(makeSession(), one)).toEqual([["info", "账号 admin 在另一处 (192.168.1.30) 以只读方式登录."]]);
    expect(describeTransitions(one, two)).toEqual([["info", "账号 admin 在另一处 (192.168.1.40) 以只读方式登录."]]);
    expect(describeTransitions(two, one)).toEqual([]);
  });

  it("warns before expiry with the minutes left and the clock time", () => {
    const now = Date.parse(at(1, 52));
    expect(expiryLine(at(2, 2), now)).toEqual([
      "warn", "登录将在 10 分钟后 (02:02) 到期. 到期后需重新登录, 板端录制不受影响.",
    ]);
    expect(expiryLine(at(2, 2), Date.parse(at(2, 2)))[1]).toContain("1 分钟后");
  });
});

describe("leaveReasonFor", () => {
  const now = Date.parse(at(12, 0));

  it("maps explicit codes", () => {
    expect(leaveReasonFor("AUTH_SESSION_KICKED", { now })).toBe("kicked");
    expect(leaveReasonFor("AUTH_SESSION_EXPIRED", { now })).toBe("expired");
    expect(leaveReasonFor("AUTH_REQUIRED", { now })).toBe("invalid");
  });

  it("reads AUTH_REQUIRED after the known expiry as expired (the cookie is gone by then)", () => {
    expect(leaveReasonFor("AUTH_REQUIRED", { expiresAt: at(11, 59), now })).toBe("expired");
    expect(leaveReasonFor("AUTH_REQUIRED", { expiresAt: at(12, 1), now })).toBe("invalid");
    expect(leaveReasonFor("AUTH_SESSION_KICKED", { expiresAt: at(11, 0), now })).toBe("kicked");
  });
});
