import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchSession, fetchSnapshot, login, logout, occupySeat, setSessionLostHandler } from "@src/shared/api/http";
import { connectStream, SESSION_CLOSE_CODE } from "@src/shared/api/stream";
import { makeBaseSnapshot, makeSession } from "@tests/support/fixtures";

const unauthorized = (code: string) =>
  Response.json({ code, object: "登录", problem: "p", next_step: "n" }, { status: 401 });

describe("session-lost reporting", () => {
  const lost = vi.fn();
  beforeEach(() => setSessionLostHandler(lost));
  afterEach(() => setSessionLostHandler(null));

  it("reports a 401 from ordinary requests with its code", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => unauthorized("AUTH_SESSION_KICKED")));
    await expect(fetchSnapshot()).resolves.toMatchObject({ kind: "error", status: 401 });
    await occupySeat();
    expect(lost.mock.calls).toEqual([["AUTH_SESSION_KICKED"], ["AUTH_SESSION_KICKED"]]);
  });

  it("leaves the 401 of login and of the session check to their callers", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => unauthorized("AUTH_INVALID_CREDENTIALS")));
    await expect(login("admin", "x")).resolves.toMatchObject({ kind: "error", detail: { code: "AUTH_INVALID_CREDENTIALS" } });
    await expect(fetchSession()).resolves.toMatchObject({ kind: "error", status: 401 });
    expect(lost).not.toHaveBeenCalled();
  });

  it("sends credentials as JSON and treats the empty 204 of logout as success", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json(makeSession()))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(login("admin", "admin")).resolves.toMatchObject({ kind: "ok", data: { account: "admin" } });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/auth/login");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ username: "admin", password: "admin" });
    await expect(logout()).resolves.toEqual({ kind: "ok", data: null });
  });
});

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  close() {}
  emit(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
}

describe("connectStream session messages", () => {
  beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeSocket);
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  const handlers = () => ({
    resumeFrom: () => null,
    onStatus: vi.fn(),
    onMessage: vi.fn(),
    onSession: vi.fn(),
    onSessionClosed: vi.fn(),
  });

  it("routes session pushes apart from state messages", () => {
    const h = handlers();
    const dispose = connectStream(h);
    const ws = FakeSocket.instances[0];
    const snapshot = makeBaseSnapshot();
    ws.emit({ type: "snapshot", rev: snapshot.rev, data: snapshot });
    ws.emit({ type: "session", data: makeSession() });
    expect(h.onMessage).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ type: "snapshot" }));
    expect(h.onSession).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ account: "admin" }));
    dispose();
  });

  it("stops on a session close instead of reconnecting", () => {
    const h = handlers();
    connectStream(h);
    FakeSocket.instances[0].onclose?.({ code: SESSION_CLOSE_CODE, reason: "AUTH_SESSION_EXPIRED" });
    vi.advanceTimersByTime(10_000);
    expect(h.onSessionClosed).toHaveBeenCalledExactlyOnceWith("AUTH_SESSION_EXPIRED");
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it("still reconnects after an ordinary drop", () => {
    const h = handlers();
    const dispose = connectStream(h);
    FakeSocket.instances[0].onclose?.({ code: 1006, reason: "" });
    vi.advanceTimersByTime(1_000);
    expect(h.onSessionClosed).not.toHaveBeenCalled();
    expect(FakeSocket.instances).toHaveLength(2);
    dispose();
  });
});
