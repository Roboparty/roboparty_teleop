import type { TaskCardView, TaskListView, TasksSummaryView } from "../../shared/api/generated/ws-stream";

/* Pure helpers for the task page. Business rules (status, flags, order, primary) come from B11;
   these only filter the backend order by tab, summary status filter and search text
   (tasks/design.md §1.4, §4.1, §5.1). */

export type TaskTab = "todo" | "done" | "all";

export const TABS: ReadonlyArray<{ id: TaskTab; label: string }> = [
  { id: "todo", label: "待采集" },
  { id: "done", label: "已完成" },
  { id: "all", label: "全部" },
];

/** Summary-bar status filters: each one shows the cards carrying the flag of the same id (design.md §4.1).
 *  `warn`: the pill turns orange (with a solid warning badge) only when the state needs attention — overdue
 *  tasks, and pending reports that include a failed or rejected one. */
export type TaskFilter = "due_soon" | "overdue" | "report";

export const FILTERS: ReadonlyArray<{
  id: TaskFilter;
  label: string;
  count: (c: TasksSummaryView["counts"]) => number;
  title: (c: TasksSummaryView["counts"]) => string;
  warn: (c: TasksSummaryView["counts"]) => boolean;
}> = [
  { id: "due_soon", label: "今明截止", count: (c) => c.due_soon, title: () => "今天或明天截止, 仍待采集的任务", warn: () => false },
  { id: "overdue", label: "已逾期", count: (c) => c.overdue, title: () => "已过截止日期, 仍待采集的任务", warn: () => true },
  {
    id: "report",
    label: "待上报",
    count: (c) => c.report_tasks,
    title: (c) =>
      c.report_issue
        ? `${c.report_tasks} 个任务共 ${c.pending_reports} 批未上报, 其中有上报失败或被平台拒收`
        : `${c.report_tasks} 个任务共 ${c.pending_reports} 批排队上报任务平台`,
    warn: (c) => c.report_issue,
  },
];

export const filterLabel = (f: TaskFilter | null) => FILTERS.find((x) => x.id === f)?.label ?? "";

export const hasFlag = (card: TaskCardView, flag: string) => card.flags.some((f) => f.id === flag);

/** Cards of one tab, in backend order, narrowed by the status filter and the (already debounced) query. */
export function visibleCards(list: TaskListView | null, tab: TaskTab, query: string, filter: TaskFilter | null = null): TaskCardView[] {
  if (!list) return [];
  const byId = new Map(list.items.map((c) => [c.id, c]));
  const q = query.trim().toLowerCase();
  return list.order[tab]
    .map((id) => byId.get(id))
    .filter((c): c is TaskCardView => Boolean(c) && (!filter || hasFlag(c!, filter)) && (!q || c!.search_text.includes(q)));
}

/** Tab chip counts; they follow the active status filter (not the search). */
export function tabCounts(list: TaskListView | null, filter: TaskFilter | null): Record<TaskTab, number> {
  if (!list) return { todo: 0, done: 0, all: 0 };
  if (!filter) return list.counts;
  const n = (tab: TaskTab) => visibleCards(list, tab, "", filter).length;
  return { todo: n("todo"), done: n("done"), all: n("all") };
}

/** Opening a filter stays on 待采集 when every match is there, otherwise switches to 全部 (design.md §4.1). */
export function filterTab(list: TaskListView, filter: TaskFilter): TaskTab {
  return visibleCards(list, "all", "", filter).every((c) => c.tab === "todo") ? "todo" : "all";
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

/** Report status: dot + text like the capture device status (.dev__sub); the dot color comes from `.is-*`. */
export const REPORT_TONE: Record<string, string> = {
  ok: "is-ok",
  warn: "is-warn",
  err: "is-err",
  neutral: "",
};

/** Progress bar tone: done → green, paused / cancelled → grey (tasks/design.md §5.2). */
export function barTone(statusId: string): "" | "ok" | "idle" {
  if (statusId === "completed") return "ok";
  if (statusId === "paused" || statusId === "cancelled") return "idle";
  return "";
}

export const pct = (n: number, target: number) => `${Math.max(0, Math.min(100, (n / Math.max(1, target)) * 100))}%`;
