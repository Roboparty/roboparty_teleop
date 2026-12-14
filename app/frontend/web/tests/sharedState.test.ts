import { afterEach, describe, expect, it, vi } from "vitest";
import type { AppSnapshot, CaptureDeltaMessage, OperatorDeltaMessage } from "../src/shared/api/generated/ws-stream";
import { applyStreamMessage } from "../src/shared/api/stream";

const base = {
  rev: 3,
  server_time_ms: 0,
  mock_mode: true,
  operator: { holder_id: "a" },
  capture: { mode: "not_ready" },
} as unknown as AppSnapshot;

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("applyStreamMessage", () => {
  it("replaces state on snapshot and merges topic deltas with their rev", () => {
    const fresh = { ...base, rev: 9 };
    expect(applyStreamMessage(null, { type: "snapshot", rev: 9, data: fresh })).toBe(fresh);

    const delta: OperatorDeltaMessage = { type: "delta", topic: "operator", rev: 4, data: { holder_id: "b" } };
    expect(applyStreamMessage(base, delta)).toEqual({ ...base, rev: 4, operator: { holder_id: "b" } });
  });

  it("merges capture deltas and advances rev while preserving operator state", () => {
    const capture = { ...base.capture, focus_preview: true };
    const delta: CaptureDeltaMessage = { type: "delta", topic: "capture", rev: 4, data: capture };
    const snapshot = applyStreamMessage(base, delta);

    expect(snapshot).toEqual({ ...base, rev: 4, capture });
    expect(snapshot?.capture).toBe(capture);
    expect(snapshot?.operator).toBe(base.operator);
    expect(base.rev).toBe(3);
    expect(base.capture).not.toBe(capture);
  });

  it("ignores deltas until a snapshot exists", () => {
    const delta: CaptureDeltaMessage = { type: "delta", topic: "capture", rev: 4, data: base.capture };
    expect(applyStreamMessage(null, delta)).toBeNull();
  });
});

describe("getClientId", () => {
  it("stays stable when sessionStorage is unavailable", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Date, "now").mockReturnValueOnce(1).mockReturnValueOnce(2);
    const { getClientId } = await import("../src/shared/api/http");
    expect(getClientId()).toBe(getClientId());
  });
});

describe("fetchSnapshot", () => {
  it.each(["not JSON", "", "null"])("rejects an unusable 200 response (%j)", async (body) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body)));
    const { fetchSnapshot } = await import("../src/shared/api/http");
    await expect(fetchSnapshot()).resolves.toMatchObject({
      kind: "error", status: 200, detail: { code: "INVALID_RESPONSE" },
    });
  });
});

describe("initial snapshot", () => {
  it("ignores a disposed connection's reply even at the same rev as the active connection", async () => {
    let finishFirst!: (response: Response) => void;
    const first = new Promise<Response>((resolve) => { finishFirst = resolve; });
    vi.stubGlobal("fetch", vi.fn().mockReturnValueOnce(first).mockResolvedValueOnce(Response.json(base)));
    vi.stubGlobal("WebSocket", class { close() {} });
    const { useAppStore } = await import("../src/shared/store/appStore");
    const { connect } = useAppStore.getState();
    const disconnectFirst = connect();
    disconnectFirst();
    const disconnectSecond = connect();
    try {
      await vi.waitFor(() => expect(useAppStore.getState().snapshot).toEqual(base));
      finishFirst(Response.json({ ...base, operator: { holder_id: "previous" } }));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(useAppStore.getState().snapshot).toEqual(base);
    } finally {
      disconnectSecond();
    }
  });
});

describe("snapshot refresh after a command", () => {
  it("does not roll back newer stream state with an older HTTP snapshot", async () => {
    const receipt = { command_id: "c1", command: "follow", status: "accepted", rev: 2 };
    const stale = { ...base, rev: 2 };
    const fetchMock = vi.fn(async (url: string) =>
      new Response(JSON.stringify(url.endsWith("/state") ? stale : receipt), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { useAppStore } = await import("../src/shared/store/appStore");
    useAppStore.setState({ connection: "reconnecting", snapshot: base });

    await expect(useAppStore.getState().sendCommand("follow")).resolves.toEqual({ ok: true });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useAppStore.getState().snapshot).toBe(base);
  });
});
