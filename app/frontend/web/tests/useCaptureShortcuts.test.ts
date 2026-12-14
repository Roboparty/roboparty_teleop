import { fireEvent, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { CaptureStateView } from "../src/shared/api/generated/ws-stream";
import { useCaptureShortcuts } from "../src/features/capture/hooks/useCaptureShortcuts";
import { makeBaseSnapshot, makeExitedWizardSnapshot } from "./fixtures/capture";

function renderShortcuts(capture: CaptureStateView | null = makeBaseSnapshot().capture) {
  const options = { capture, suspended: false, onCommand: vi.fn(), onWarn: vi.fn() };
  return { options, ...renderHook(useCaptureShortcuts, { initialProps: options }) };
}

describe("useCaptureShortcuts", () => {
  it.each([
    ["b", "record_start"], ["A", "follow"], ["x", "restore"],
    ["S", "stop_save"], ["e", "publish_toggle"], ["c", "calib_open"],
  ])("dispatches %s as %s and prevents its browser default", (key, cmd) => {
    const { options } = renderShortcuts();
    const allowed = fireEvent.keyDown(window, { key });
    expect(options.onCommand).toHaveBeenCalledExactlyOnceWith(cmd);
    expect(allowed).toBe(false);
  });

  it.each(["ctrlKey", "metaKey", "altKey", "repeat"])("ignores keys with %s", (flag) => {
    const { options } = renderShortcuts();
    expect(fireEvent.keyDown(window, { key: "s", [flag]: true })).toBe(true);
    expect(options.onCommand).not.toHaveBeenCalled();
  });

  it("leaves unrelated keys alone", () => {
    const { options } = renderShortcuts();
    expect(fireEvent.keyDown(window, { key: "Escape" })).toBe(true);
    expect(options.onCommand).not.toHaveBeenCalled();
  });

  it.each(["input", "textarea", "select", "menu", "dialog", "editable"])(
    "does not dispatch from a focused %s and resumes after focus leaves it",
    (kind) => {
      const { options } = renderShortcuts();
      const container = document.createElement("div");
      const input = document.createElement(["input", "textarea", "select"].includes(kind) ? kind : "button");
      if (kind === "menu" || kind === "dialog") container.setAttribute("role", kind);
      // jsdom does not implement the browser's isContentEditable getter.
      if (kind === "editable") Object.defineProperty(input, "isContentEditable", { value: true });
      container.append(input);
      document.body.append(container);
      try {
        input.focus();
        expect(fireEvent.keyDown(input, { key: "s" })).toBe(true);
        expect(options.onCommand).not.toHaveBeenCalled();
        input.blur();
        fireEvent.keyDown(window, { key: "s" });
        expect(options.onCommand).toHaveBeenCalledExactlyOnceWith("stop_save");
      } finally {
        container.remove();
      }
    },
  );

  it.each(["suspended", "disabled", "calibration", "wizard"])(
    "pauses for %s and resumes using the latest options",
    (reason) => {
      const { options, rerender } = renderShortcuts();
      const capture = { ...options.capture! };
      if (reason === "disabled") capture.shortcuts_enabled = false;
      if (reason === "calibration") capture.calib = { stage: 1, ready: false };
      if (reason === "wizard") capture.wizard = makeExitedWizardSnapshot().wizard;
      rerender({ ...options, capture, suspended: reason === "suspended" });
      fireEvent.keyDown(window, { key: "a" });
      expect(options.onCommand).not.toHaveBeenCalled();

      const onCommand = vi.fn();
      rerender({ ...options, onCommand });
      fireEvent.keyDown(window, { key: "a" });
      expect(options.onCommand).not.toHaveBeenCalled();
      expect(onCommand).toHaveBeenCalledExactlyOnceWith("follow");
    },
  );

  it("ignores keys until a snapshot arrives", () => {
    const { options, rerender } = renderShortcuts(null);
    fireEvent.keyDown(window, { key: "a" });
    expect(options.onCommand).not.toHaveBeenCalled();
    rerender({ ...options, capture: makeBaseSnapshot().capture });
    fireEvent.keyDown(window, { key: "a" });
    expect(options.onCommand).toHaveBeenCalledExactlyOnceWith("follow");
  });

  it("warns for PICO calibration and uses the latest warning callback", () => {
    const { options, rerender } = renderShortcuts({ ...makeBaseSnapshot().capture, device: "pico" });
    const onWarn = vi.fn();
    rerender({ ...options, onWarn });
    fireEvent.keyDown(window, { key: "c" });
    expect(options.onCommand).not.toHaveBeenCalled();
    expect(options.onWarn).not.toHaveBeenCalled();
    expect(onWarn).toHaveBeenCalledExactlyOnceWith("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准");
  });

  it("removes the keyboard listener on unmount", () => {
    const { options, unmount } = renderShortcuts();
    unmount();
    fireEvent.keyDown(window, { key: "s" });
    expect(options.onCommand).not.toHaveBeenCalled();
  });
});
