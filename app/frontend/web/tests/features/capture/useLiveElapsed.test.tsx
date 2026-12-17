import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useLiveElapsed } from "@src/features/capture/hooks/useLiveElapsed";

afterEach(() => vi.useRealTimers());

it("freezes the displayed duration when the board reports saving", () => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  vi.setSystemTime(new Date("2026-12-17T10:00:00Z"));
  const { result, rerender } = renderHook(
    ({ elapsed, at, running }) => useLiveElapsed(elapsed, at, running),
    { initialProps: { elapsed: 10, at: Date.now(), running: true } },
  );
  act(() => vi.advanceTimersByTime(5000));
  expect(result.current).toBe("00:15");
  rerender({ elapsed: 15, at: Date.now(), running: false });
  act(() => vi.advanceTimersByTime(60000));
  expect(result.current).toBe("00:15");
});
