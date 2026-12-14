import { describe, expect, it } from "vitest";
import {
  firstPending,
  isCapturing,
  keyboardKey,
  keysText,
  mainView,
  nextStage,
} from "@src/features/capture/captureView";
import { makeBaseSnapshot, makePrecheck, makeReview } from "@tests/support/fixtures";

// Batch state, trial, precheck available, entered, expected ready view, next stage.
const readyCases = [
  ["draft", false, false, false, "beats", null],
  ["draft", false, false, true, "beats", null],
  ["draft", false, true, false, "checklist", "precheck"],
  ["draft", false, true, true, "precheck", "precheck"],
  ["draft", true, false, false, "checklist", "trial"],
  ["draft", true, false, true, "checklist", "trial"],
  ["draft", true, true, false, "checklist", "trial"],
  ["draft", true, true, true, "checklist", "trial"],
  ["open", false, false, false, "beats", null],
  ["open", false, false, true, "beats", null],
  ["open", false, true, false, "beats", null],
  ["open", false, true, true, "beats", null],
  ["open", true, false, false, "beats", null],
  ["open", true, false, true, "beats", null],
  ["open", true, true, false, "beats", null],
  ["open", true, true, true, "beats", null],
] as const;

const modes = ["not_ready", "ready", "capturing", "saving", "review"] as const;

describe.each(modes)("capture view in %s mode", (mode) => {
  it.each(readyCases)(
    "selects a view for %s batch, trial=%s, precheck=%s, entered=%s",
    (state, trial, hasPrecheck, entered, readyKind, stage) => {
      const capture = makeBaseSnapshot().capture;
      capture.mode = mode;
      capture.batch = { ...capture.batch!, state, trial };
      capture.precheck = hasPrecheck ? makePrecheck() : null;
      capture.review = makeReview();
      const expected = {
        not_ready: "checklist",
        ready: readyKind,
        capturing: "beats",
        saving: "beats",
        review: "review",
      };

      const view = mainView(capture, entered);

      expect(view.kind).toBe(expected[mode]);
      expect(nextStage(capture)).toBe(mode === "ready" ? stage : null);
      if (view.kind === "checklist") expect(view.stage).toBe(mode === "ready" ? stage : null);
      if (view.kind === "precheck") expect(view.precheck).toBe(capture.precheck);
      if (view.kind === "review") expect(view.review).toBe(capture.review);
    },
  );
});

describe("capture view boundaries", () => {
  it("falls back to beats when review data is absent", () => {
    const capture = { ...makeBaseSnapshot().capture, mode: "review" as const, review: null };
    expect(mainView(capture, false)).toEqual({ kind: "beats" });
  });

  it("does not enter precheck without a draft batch", () => {
    const capture = { ...makeBaseSnapshot().capture, mode: "ready" as const, batch: null, precheck: makePrecheck() };
    expect(nextStage(capture)).toBeNull();
    expect(mainView(capture, true)).toEqual({ kind: "beats" });
  });

  it.each(modes)("treats %s as live only during recording or saving", (mode) => {
    expect(isCapturing({ ...makeBaseSnapshot().capture, mode })).toBe(["capturing", "saving"].includes(mode));
  });
});

describe("firstPending", () => {
  it("prefers an actionable item over one waiting on prerequisites", () => {
    const checks = makeBaseSnapshot().capture.checks;
    checks[0].blocked = "等待前置条件";
    expect(firstPending(checks)).toBe(checks[2]);
  });

  it("falls back to the first unpassed item when all pending items are blocked", () => {
    const checks = makeBaseSnapshot().capture.checks.map((check) => ({ ...check, blocked: "等待前置条件" }));
    expect(firstPending(checks)).toBe(checks[0]);
  });

  it("returns null when every item has passed", () => {
    expect(firstPending(makeBaseSnapshot().capture.checks.map((check) => ({ ...check, pass: true })))).toBeNull();
  });

  it("returns null for an empty checklist", () => {
    expect(firstPending([])).toBeNull();
  });
});

describe("key hints", () => {
  it("selects the keyboard hint and retains all device hints in display order", () => {
    const keys = [{ dev: "手柄", key: "A" }, { dev: "键盘", key: "S" }];
    expect(keyboardKey(keys)).toBe("S");
    expect(keysText(keys)).toBe("手柄 A / 键盘 S");
    expect(keyboardKey(keys.slice(0, 1))).toBeUndefined();
  });

  it.each([undefined, null, []])("accepts absent key hints (%j)", (keys) => {
    expect(keyboardKey(keys)).toBeUndefined();
    expect(keysText(keys)).toBe("");
  });
});
