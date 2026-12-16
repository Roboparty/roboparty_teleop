import type { TaskCardView, TaskListView } from "../../shared/api/generated/ws-stream";

/* Pure helpers for the task page. Business rules (status, flags, order, primary) come from B11;
   these only filter the backend order by tab and search text (tasks/design.md §1.4, §5.1). */

export type TaskTab = "todo" | "done" | "all";

export const TABS: ReadonlyArray<{ id: TaskTab; label: string }> = [
  { id: "todo", label: "待采集" },
  { id: "done", label: "已完成" },
  { id: "all", label: "全部" },
];

/** Cards of one tab, in backend order, filtered by the (already debounced) query. */
export function visibleCards(list: TaskListView | null, tab: TaskTab, query: string): TaskCardView[] {
  if (!list) return [];
  const byId = new Map(list.items.map((c) => [c.id, c]));
  const q = query.trim().toLowerCase();
  return list.order[tab]
    .map((id) => byId.get(id))
    .filter((c): c is TaskCardView => Boolean(c) && (!q || c!.search_text.includes(q)));
}

/** The tab that shows `id`: the current tab if it does, otherwise "all" (tasks/design.md §5.1). */
export function tabShowing(list: TaskListView, id: string, current: TaskTab): TaskTab {
  return list.order[current].includes(id) ? current : "all";
}

/** Keep the selection while it stays visible, otherwise fall back to the first visible card. */
export function keepSelection(visible: TaskCardView[], selected: string | null): string | null {
  if (selected && visible.some((c) => c.id === selected)) return selected;
  return visible[0]?.id ?? null;
}

export function taskPath(id: string | null): string {
  return id ? `/tasks/${encodeURIComponent(id)}` : "/tasks";
}

export const FLAG_TAG: Record<string, string> = {
  brand: "tag--primary",
  ok: "tag--ok",
  warn: "tag--warn",
  "warn-soft": "tag--warn",
  neutral: "",
  priority: "",
};

export const REPORT_TONE: Record<string, string> = {
  ok: "tk-report--ok",
  warn: "tk-report--warn",
  err: "tk-report--err",
  neutral: "",
};

/** Progress bar tone: done → green, paused / cancelled → grey (tasks/design.md §5.2). */
export function barTone(statusId: string): "" | "ok" | "idle" {
  if (statusId === "completed") return "ok";
  if (statusId === "paused" || statusId === "cancelled") return "idle";
  return "";
}

export const pct = (n: number, target: number) => `${Math.max(0, Math.min(100, (n / Math.max(1, target)) * 100))}%`;
