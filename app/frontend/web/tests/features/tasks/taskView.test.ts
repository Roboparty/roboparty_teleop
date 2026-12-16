import { describe, expect, it } from "vitest";
import { barTone, keepSelection, pct, tabShowing, taskPath, visibleCards } from "@src/features/tasks/taskView";
import { applyStreamMessage } from "@src/shared/api/stream";
import { makeBaseSnapshot, makeTaskCard, makeTaskList, makeTasksSummary } from "@tests/support/fixtures";

const a = makeTaskCard("a", { search_text: "抓取水杯 pick_cup 王组长" });
const b = makeTaskCard("b", { search_text: "折叠毛巾 fold_towel 赵工" });
const c = makeTaskCard("c", { tab: "done", search_text: "堆叠积木 stack_blocks 王组长" });
const list = makeTaskList([b, a, c], { order: { todo: ["a", "b"], done: ["c"], all: ["a", "b", "c"] } });

describe("taskView", () => {
  it("keeps backend order and filters by search text only", () => {
    expect(visibleCards(list, "todo", "").map((x) => x.id)).toEqual(["a", "b"]);
    expect(visibleCards(list, "all", " 王组长 ").map((x) => x.id)).toEqual(["a", "c"]);
    expect(visibleCards(list, "todo", "FOLD").map((x) => x.id)).toEqual(["b"]);
    expect(visibleCards(null, "todo", "")).toEqual([]);
  });

  it("keeps a visible selection and otherwise falls back to the first card", () => {
    const todo = visibleCards(list, "todo", "");
    expect(keepSelection(todo, "b")).toBe("b");
    expect(keepSelection(todo, "c")).toBe("a");
    expect(keepSelection([], "a")).toBeNull();
  });

  it("switches to 全部 only when the current tab does not show the task", () => {
    expect(tabShowing(list, "a", "todo")).toBe("todo");
    expect(tabShowing(list, "c", "todo")).toBe("all");
    expect(tabShowing(list, "c", "done")).toBe("done");
  });

  it("builds task paths and progress widths", () => {
    expect(taskPath(null)).toBe("/tasks");
    expect(taskPath("a b")).toBe("/tasks/a%20b");
    expect(pct(30, 60)).toBe("50%");
    expect(pct(90, 60)).toBe("100%");
    expect(barTone("completed")).toBe("ok");
    expect(barTone("paused")).toBe("idle");
    expect(barTone("in_progress")).toBe("");
  });
});

describe("stream", () => {
  it("merges a tasks delta into the snapshot", () => {
    const snap = makeBaseSnapshot();
    const tasks = makeTasksSummary({ rev: 9, home: "capture" });
    const next = applyStreamMessage(snap, { type: "delta", topic: "tasks", rev: 99, data: tasks });
    expect(next?.tasks.home).toBe("capture");
    expect(next?.rev).toBe(99);
    expect(next?.capture).toBe(snap.capture);
  });
});
