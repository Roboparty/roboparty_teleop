import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useScopedFullscreen } from "../src/features/capture/hooks/useScopedFullscreen";

const originalFullscreenElement = Object.getOwnPropertyDescriptor(document, "fullscreenElement");
const originalExitFullscreen = Object.getOwnPropertyDescriptor(document, "exitFullscreen");

let container: HTMLDivElement;
let other: HTMLDivElement;
let fullscreenElement: Element | null;
const exitFullscreen = vi.fn<() => Promise<void>>().mockResolvedValue(undefined);
const requestFullscreen = vi.fn<() => Promise<void>>().mockResolvedValue(undefined);

beforeEach(() => {
  container = document.createElement("div");
  other = document.createElement("div");
  document.body.append(container, other);
  fullscreenElement = null;
  exitFullscreen.mockClear();
  requestFullscreen.mockClear();
  Object.defineProperties(document, {
    fullscreenElement: { configurable: true, get: () => fullscreenElement },
    exitFullscreen: { configurable: true, value: exitFullscreen },
  });
  Object.defineProperty(container, "requestFullscreen", { configurable: true, value: requestFullscreen });
});

afterEach(() => {
  cleanup();
  for (const [key, descriptor] of [
    ["fullscreenElement", originalFullscreenElement], ["exitFullscreen", originalExitFullscreen],
  ] as const) {
    if (descriptor) Object.defineProperty(document, key, descriptor);
    else Reflect.deleteProperty(document, key);
  }
  container.remove();
  other.remove();
});

function renderFullscreen(allowed = true) {
  const ref = { current: container };
  return renderHook(({ allowed }) => useScopedFullscreen(ref, allowed), { initialProps: { allowed } });
}

function changeFullscreen(element: Element | null) {
  fullscreenElement = element;
  act(() => document.dispatchEvent(new Event("fullscreenchange")));
}

describe("useScopedFullscreen", () => {
  it("requests fullscreen for its own container and exits on the next toggle", () => {
    const { result } = renderFullscreen();
    act(() => result.current.toggle());
    expect(requestFullscreen).toHaveBeenCalledOnce();
    changeFullscreen(container);
    expect(result.current.isFullscreen).toBe(true);
    act(() => result.current.toggle());
    expect(exitFullscreen).toHaveBeenCalledOnce();
    changeFullscreen(null);
    expect(result.current.isFullscreen).toBe(false);
  });

  it("exits its fullscreen when capture finishes", () => {
    const { rerender } = renderFullscreen();
    changeFullscreen(container);
    rerender({ allowed: false });
    expect(exitFullscreen).toHaveBeenCalledOnce();
  });

  it("also owns fullscreen for a descendant of the container", () => {
    const child = document.createElement("div");
    container.append(child);
    const { result, rerender } = renderFullscreen();
    changeFullscreen(child);
    expect(result.current.isFullscreen).toBe(true);
    rerender({ allowed: false });
    expect(exitFullscreen).toHaveBeenCalledOnce();
  });

  it("does not automatically exit another container's fullscreen", () => {
    const { result, rerender } = renderFullscreen();
    changeFullscreen(other);
    expect(result.current.isFullscreen).toBe(false);
    rerender({ allowed: false });
    expect(exitFullscreen).not.toHaveBeenCalled();
  });

  it("does not request an exit when the page is not fullscreen", () => {
    const { rerender } = renderFullscreen();
    rerender({ allowed: false });
    expect(exitFullscreen).not.toHaveBeenCalled();
  });
});
