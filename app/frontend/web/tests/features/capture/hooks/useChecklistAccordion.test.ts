import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useChecklistAccordion } from "@src/features/capture/hooks/useChecklistAccordion";
import { makeBaseSnapshot } from "@tests/support/fixtures";

function renderAccordion() {
  const checks = makeBaseSnapshot().capture.checks;
  return { checks, ...renderHook(({ checks }) => useChecklistAccordion(checks), { initialProps: { checks } }) };
}

describe("useChecklistAccordion", () => {
  it("opens the first actionable pending item and advances when it passes", () => {
    const { checks, result, rerender } = renderAccordion();
    expect(result.current).toMatchObject({ openId: "task", activeId: "task" });

    rerender({ checks: checks.map((check) => ({ ...check, pass: check.id === "task" || check.pass })) });
    expect(result.current).toMatchObject({ openId: "robot", activeId: "robot" });

    rerender({ checks: checks.map((check) => ({ ...check, pass: true })) });
    expect(result.current).toMatchObject({ openId: null, activeId: null });
  });

  it("preserves a manual choice until that item's pass state changes", () => {
    const { checks, result, rerender } = renderAccordion();
    act(() => result.current.toggle("robot"));
    rerender({ checks: checks.map((check) => ({ ...check, summary: "状态已刷新" })) });
    expect(result.current).toMatchObject({ openId: "robot", activeId: "robot" });

    rerender({ checks: checks.map((check) => ({ ...check, pass: check.id === "robot" || check.pass })) });
    expect(result.current).toMatchObject({ openId: "task", activeId: "task" });
  });

  it("keeps a manual collapse across snapshots until the first pending item changes", () => {
    const { checks, result, rerender } = renderAccordion();
    act(() => result.current.toggle("task"));
    rerender({ checks: checks.map((check) => ({ ...check })) });
    expect(result.current).toMatchObject({ openId: null, activeId: "task" });

    rerender({ checks: checks.map((check) => ({ ...check, pass: check.id === "task" || check.pass })) });
    expect(result.current).toMatchObject({ openId: "robot", activeId: "robot" });
  });

  it("returns to automatic selection on reset", () => {
    const { result } = renderAccordion();
    act(() => result.current.toggle("robot"));
    act(() => result.current.reset());
    expect(result.current).toMatchObject({ openId: "task", activeId: "task" });
  });

  it("falls back when a manually selected item disappears and ignores unknown ids", () => {
    const { checks, result, rerender } = renderAccordion();
    act(() => result.current.toggle("robot"));
    rerender({ checks: checks.filter((check) => check.id !== "robot") });
    expect(result.current).toMatchObject({ openId: "task", activeId: "task" });
    act(() => result.current.toggle("missing"));
    expect(result.current).toMatchObject({ openId: "task", activeId: "task" });
  });

  it("accepts an empty checklist while the initial snapshot is loading", () => {
    const { result } = renderHook(() => useChecklistAccordion([]));
    expect(result.current).toMatchObject({ openId: null, activeId: null });
  });
});
