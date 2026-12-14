import { describe, expect, it } from "vitest";
import type { AppSnapshot, CaptureDeltaMessage, OperatorDeltaMessage } from "@src/shared/api/generated/ws-stream";
import { applyStreamMessage } from "@src/shared/api/stream";

const base = {
  rev: 3,
  server_time_ms: 0,
  mock_mode: true,
  operator: { holder_id: "a" },
  capture: { mode: "not_ready" },
} as unknown as AppSnapshot;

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
