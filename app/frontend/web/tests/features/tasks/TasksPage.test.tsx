import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TaskDetailView, TaskListView } from "@src/shared/api/generated/ws-stream";
import { useAppStore } from "@src/shared/store/appStore";
import {
  makeBaseSnapshot,
  makeTaskCard,
  makeTaskDetail,
  makeTaskList,
  makeTasksSummary,
} from "@tests/support/fixtures";
import { setupAppStore } from "@tests/support/store";

const http = vi.hoisted(() => ({
  fetchMyTasks: vi.fn(),
  fetchTaskDetail: vi.fn(),
  requestTaskSync: vi.fn(),
  retryTaskReport: vi.fn(),
}));
vi.mock("@src/shared/api/http", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@src/shared/api/http")>()),
  ...http,
}));

const { TasksPage } = await import("@src/features/tasks/TasksPage");

const store = setupAppStore();

const pick = makeTaskCard("pick", { title: "抓取水杯放入托盘", code: "pick_cup", flags: [{ id: "high", label: "高优先", tone: "priority" }] });
const fold = makeTaskCard("fold", { title: "折叠毛巾", code: "fold_towel", search_text: "折叠毛巾 fold_towel 王组长" });
const done = makeTaskCard("done", {
  title: "堆叠积木",
  code: "stack_blocks",
  tab: "done",
  status: { id: "completed", label: "已采完" },
  progress: { platform: 30, pending: 0, rejected: 0, current: 0, settled: 30, done: 30, remaining: 0 },
  target: 30,
});
let list: TaskListView;
let details: Record<string, TaskDetailView>;

function Probe() {
  const { pathname } = useLocation();
  return <output data-testid="path">{pathname}</output>;
}

function renderPage(path = "/tasks", navigation = false) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/tasks" element={<TasksPage />} />
        <Route path="/tasks/:taskId" element={<TasksPage />} />
        <Route path="*" element={<p>其他页面</p>} />
      </Routes>
      {navigation && <Link to="/capture">测试采集入口</Link>}
      {navigation && <Link to="/tasks/fold">测试任务链接</Link>}
      <Probe />
    </MemoryRouter>,
  );
}

const path = () => screen.getByTestId("path").textContent;
const detailTitle = () => screen.getByRole("heading", { level: 2, name: /任务详情|抓取|折叠|堆叠/ });

beforeEach(() => {
  list = makeTaskList([pick, fold, done]);
  details = {
    pick: makeTaskDetail(pick),
    fold: makeTaskDetail(fold),
    done: makeTaskDetail(done, {
      primary: { label: "去采集", action: "select", enabled: false, reason: "该任务已采满 30 段.", secondary: null },
    }),
  };
  http.fetchMyTasks.mockImplementation(async () => ({ kind: "ok", data: list }));
  http.fetchTaskDetail.mockImplementation(async (id: string) =>
    details[id] ? { kind: "ok", data: details[id] } : { kind: "error", status: 404, detail: { code: "TASK_NOT_FOUND", object: "任务", problem: "x", next_step: "" } },
  );
  http.requestTaskSync.mockResolvedValue({ kind: "ok", data: { state: "syncing", rev: 1 } });
  http.retryTaskReport.mockResolvedValue({ kind: "ok", data: { report_id: "r1", state: "pending", rev: 1 } });
});

describe("TasksPage", () => {
  it("renders the backend list and the first task's detail, and keeps the URL on it", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 })).toBeInTheDocument();
    const options = screen.getAllByRole("option");
    expect(options.map((o) => o.getAttribute("data-task-id"))).toEqual(["pick", "fold"]);
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(within(options[0]).getByText("高优先")).toBeInTheDocument();
    await waitFor(() => expect(path()).toBe("/tasks/pick"));
    expect(screen.getByRole("tab", { name: /待采集/ })).toHaveTextContent("2");
    expect(screen.getByRole("button", { name: "去采集" })).toBeEnabled();
    // Summary bar counts and sync text come straight from the snapshot.
    expect(screen.getByRole("button", { name: /今明截止/ })).toHaveTextContent("1");
    // Status filters are the data page todo pills: all three always shown, with a fixed-width count badge.
    const bar = screen.getByRole("region", { name: "我的任务概览" });
    expect(within(bar).getAllByRole("button", { name: /今明截止|已逾期|待上报/ })).toHaveLength(3);
    expect(within(bar).getByRole("button", { name: /今明截止/ }).querySelector(".dp-num--primary")).not.toBeNull();
    // Tabs are the data page tabs: aria-selected, not radio.
    expect(screen.getByRole("tab", { name: /待采集/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("已同步 12:03")).toBeInTheDocument();
  });

  it("selects a task for the draft batch and goes to capture", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "去采集" }));
    await waitFor(() => expect(screen.getByText("其他页面")).toBeInTheDocument());
    expect(store.sendCommand).toHaveBeenCalledWith("task_select", { taskId: "pick", from: "tasks" });
    expect(path()).toBe("/capture");
  });

  it("shows a rejected selection next to the button and stays", async () => {
    store.sendCommand.mockResolvedValueOnce({ ok: false, error: "本批次已绑定任务, 不可更换." });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "去采集" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("本批次已绑定任务, 不可更换.");
    await waitFor(() => expect(path()).toBe("/tasks/pick"));
  });

  it("renders an unavailable primary with the backend reason and secondary entry", async () => {
    details.pick = makeTaskDetail(pick, {
      primary: {
        label: "去采集", action: "select", enabled: false,
        reason: "当前批次 B 正在采集 fold_towel. 结束该批次后才能换任务.",
        secondary: { label: "回到采集", action: "goto_capture" },
      },
    });
    renderPage();
    const primary = await screen.findByRole("button", { name: "去采集" });
    // Unavailable but focusable (data-page actionBtn): aria-disabled, the reason above it, and a click does nothing.
    expect(primary).toHaveAttribute("aria-disabled", "true");
    expect(primary).not.toBeDisabled();
    expect(primary).toHaveAccessibleDescription("当前批次 B 正在采集 fold_towel. 结束该批次后才能换任务.");
    fireEvent.click(primary);
    expect(store.sendCommand).not.toHaveBeenCalled();
    await waitFor(() => expect(path()).toBe("/tasks/pick"));
    expect(screen.getByText("当前批次 B 正在采集 fold_towel. 结束该批次后才能换任务.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "回到采集" }));
    expect(path()).toBe("/capture");
  });

  it("filters by search text, follows the URL, and clears selection when nothing matches", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderPage();
      await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 });
      fireEvent.change(screen.getByPlaceholderText("搜索任务名 / 代号 / 分配人"), { target: { value: "折叠" } });
      await act(async () => vi.advanceTimersByTime(250));
      await waitFor(() => expect(path()).toBe("/tasks/fold"));
      expect(screen.getAllByRole("option")).toHaveLength(1);
      expect(await screen.findByRole("heading", { name: "折叠毛巾", level: 2 })).toBeInTheDocument();

      fireEvent.change(screen.getByPlaceholderText("搜索任务名 / 代号 / 分配人"), { target: { value: "不存在" } });
      await act(async () => vi.advanceTimersByTime(250));
      await waitFor(() => expect(path()).toBe("/tasks"));
      expect(screen.getByText('没有匹配 "不存在" 的任务')).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "去采集" })).not.toBeInTheDocument();
      // Data-page empty state: 32 px icon, 18 px title, one secondary "清除筛选" that clears the search too.
      const empty = screen.getByRole("heading", { level: 3, name: '没有匹配 "不存在" 的任务' }).parentElement!;
      expect(empty.querySelector(".ico--xl")).not.toBeNull();
      fireEvent.click(within(empty).getByRole("button", { name: "清除筛选" }));
      await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2));
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens a task link outside the current tab under 全部", async () => {
    renderPage("/tasks/done");
    expect(await screen.findByRole("heading", { name: "堆叠积木", level: 2 })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("tab", { name: /全部/ })).toHaveAttribute("aria-selected", "true"));
    // The button keeps the action label; the status tag says 已采完.
    const primary = screen.getByRole("button", { name: "去采集" });
    expect(primary).toHaveAttribute("aria-disabled", "true");
    expect(primary).not.toBeDisabled();
    expect(primary).toHaveAccessibleDescription("该任务已采满 30 段.");
    expect(path()).toBe("/tasks/done");
  });

  it("falls back from an unknown task link to the default selection", async () => {
    renderPage("/tasks/nope");
    await waitFor(() => expect(path()).toBe("/tasks/pick"));
  });

  it("moves the selection with arrow keys and keeps focus on the card", async () => {
    renderPage();
    await waitFor(() => expect(path()).toBe("/tasks/pick"));
    const first = screen.getAllByRole("option")[0];
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    await waitFor(() => expect(path()).toBe("/tasks/fold"));
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(screen.getAllByRole("option")[1], { key: "Enter" });
    await waitFor(() => expect(screen.getByRole("heading", { name: "折叠毛巾", level: 2 })).toHaveFocus());
  });

  it("refetches list and detail after tasks.rev moves", async () => {
    renderPage();
    await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 });
    const before = http.fetchMyTasks.mock.calls.length;
    list = makeTaskList([makeTaskCard("pick", { ...pick, title: "抓取水杯 (已更新)" }), fold, done]);
    details.pick = makeTaskDetail(list.items[0]);
    const snap = makeBaseSnapshot();
    act(() => useAppStore.setState({ snapshot: { ...snap, tasks: makeTasksSummary({ rev: 2 }) } }));
    expect(await screen.findByRole("heading", { name: "抓取水杯 (已更新)", level: 2 })).toBeInTheDocument();
    expect(http.fetchMyTasks.mock.calls.length).toBe(before + 1);
  });

  it("uses summary counts as status filters over the list, cleared by a second click", async () => {
    const soon = makeTaskCard("fold", { ...fold, flags: [{ id: "due_soon", label: "今明截止", tone: "warn-soft" }] });
    list = makeTaskList([pick, soon, done]);
    renderPage();
    await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 });
    // The 待采集 count lives on the tab only, not in the overview bar.
    const bar = screen.getByRole("region", { name: "我的任务概览" });
    expect(within(bar).queryByText(/待采集/)).not.toBeInTheDocument();
    // Data-page pills: all three shown; only the selected one is blue (is-primary), the others carry the badge tone.
    expect(within(bar).getAllByRole("button", { name: /今明截止|已逾期|待上报/ })).toHaveLength(3);
    const chip = within(bar).getByRole("button", { name: /今明截止/ });
    expect(chip).toHaveAttribute("aria-pressed", "false");
    expect(chip).toHaveClass("sb-pill");
    expect(chip).not.toHaveClass("is-warn");
    fireEvent.click(chip);
    await waitFor(() => expect(path()).toBe("/tasks/fold"));
    expect(screen.getAllByRole("option").map((o) => o.getAttribute("data-task-id"))).toEqual(["fold"]);
    expect(chip).toHaveAttribute("aria-pressed", "true");
    expect(chip).toHaveClass("is-primary");
    expect(screen.getByRole("tab", { name: /待采集/ })).toHaveTextContent("1");
    expect(screen.getByRole("tab", { name: /待采集/ }).querySelector(".dp-num")).toHaveTextContent("1");
    // A tab without matches offers one secondary "清除筛选" (secondary), which clears the status filter.
    fireEvent.click(screen.getByRole("tab", { name: /已完成/ }));
    expect(await screen.findByText('"已完成" 中没有今明截止的任务')).toBeInTheDocument();
    const clear = screen.getByRole("button", { name: "清除筛选" });
    expect(clear).toHaveClass("btn", "btn--secondary");
    fireEvent.click(clear);
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(1));
    expect(chip).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByRole("tab", { name: /待采集/ }));
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2));
    // Tabs move with ← → and keep focus on the selected one.
    const todo = screen.getByRole("tab", { name: /待采集/ });
    todo.focus();
    fireEvent.keyDown(todo, { key: "ArrowRight" });
    await waitFor(() => expect(screen.getByRole("tab", { name: /已完成/ })).toHaveAttribute("aria-selected", "true"));
    await waitFor(() => expect(screen.getByRole("tab", { name: /已完成/ })).toHaveFocus());
  });

  it("renders the detail like a capture task card", async () => {
    details.pick = makeTaskDetail(makeTaskCard("pick", { ...pick, current: false }), {
      stale: true,
      primary: {
        label: "去采集", action: "select", enabled: false,
        reason: "当前批次 B 正在采集 fold_towel. 结束该批次后才能换任务.",
        secondary: { label: "回到采集", action: "goto_capture" },
      },
      batches: [{
        batch_id: "b1", name: "20261214-上午", current: false, live: false, started_at: "12-14 09:20", wearer: "李明", valid: 4,
        report: { state: "acked", label: "已上报 12-14 18:20", tone: "ok", title: null, report_id: "r1" },
        retry_enabled: false, data_href: null,
      }],
    });
    const { container } = renderPage();
    await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 });
    // Hero: title + tags only; the code (with copy) and assignment are requirement metrics.
    expect(container.querySelector(".panel-hero__sub")).toBeNull();
    const code = screen.getByText("录制代号").closest(".res")!;
    expect(within(code as HTMLElement).getByText("pick_cup")).toHaveClass("res__code");
    expect(within(code as HTMLElement).getByRole("button", { name: "复制录制代号" })).toHaveClass("bb-copy");
    expect(screen.getByText("分配人")).toBeInTheDocument();
    expect(screen.getByText("分配时间")).toBeInTheDocument();
    // Stale cache: warning section + tag instead of a sub line.
    expect(screen.getByText("可能已更新")).toHaveClass("tag--warn");
    expect(screen.getByText("任务要求").closest(".sec")).toHaveClass("is-stale");
    // Footer: secondary left of the primary, both 56 px buttons.
    const foot = container.querySelector(".panel__foot .flow-actions")!;
    expect(foot).toHaveClass("flow-actions--pair");
    expect(within(foot as HTMLElement).getAllByRole("button").map((b) => b.textContent)).toEqual(["回到采集", "去采集"]);
    // Report status: dot + text.
    const report = screen.getByText("已上报 12-14 18:20").closest(".tk-report")!;
    expect(report).toHaveClass("is-ok");
    expect(report.querySelector(".sb-dot")).not.toBeNull();
    // Cards carry no current-batch side bar class.
    expect(container.querySelector(".tk-item.is-current")).toBeNull();
  });

  it("asks for a sync and re-sends a rejected report", async () => {
    details.pick = makeTaskDetail(pick, {
      batches: [{
        batch_id: "b1", name: "20261214-上午", current: false, live: false, started_at: "12-14 09:20", wearer: "李明", valid: 4,
        report: { state: "rejected", label: "平台拒收", tone: "err", title: "任务平台拒收.", report_id: "r1" },
        retry_enabled: true, data_href: "/data?batch=20261214-%E4%B8%8A%E5%8D%88",
      }],
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "同步" }));
    expect(http.requestTaskSync).toHaveBeenCalledTimes(1);
    // Retry is a small secondary action button, the data-page entry stays a link.
    const retry = await screen.findByRole("button", { name: "重新上报" });
    expect(retry).toHaveClass("btn", "btn--secondary", "btn--sm");
    fireEvent.click(retry);
    await waitFor(() => expect(http.retryTaskReport).toHaveBeenCalledWith("r1"));
    expect(screen.getByRole("link", { name: "在数据页查看" })).toHaveAttribute("href", "/data?batch=20261214-%E4%B8%8A%E5%8D%88");
  });

  it("labels the bound draft batch row as 草稿, not as sending", async () => {
    details.pick = makeTaskDetail(pick, {
      batches: [{
        batch_id: "b2", name: "20261216-上午", current: true, live: false, started_at: "未开始", wearer: "张三", valid: 0,
        report: { state: "draft", label: "草稿", tone: "neutral", title: null, report_id: null },
        retry_enabled: false, data_href: null,
      }],
    });
    renderPage();
    const row = (await screen.findByText("20261216-上午")).closest("tr")!;
    expect(row).toHaveTextContent("草稿");
    expect(row).not.toHaveTextContent("上报中…");
  });

  it("offers a trial run when nothing is waiting", async () => {
    list = makeTaskList([done]);
    renderPage();
    expect(await screen.findByText("暂无待采集任务")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "体验一段" }));
    await waitFor(() => expect(store.sendCommand).toHaveBeenCalledWith("trial_select", {}));
    await waitFor(() => expect(path()).toBe("/capture"));
  });

  it("shows the signed-out placeholder", async () => {
    const snap = makeBaseSnapshot();
    useAppStore.setState({
      snapshot: {
        ...snap,
        tasks: makeTasksSummary({
          account: { state: "signed_out", account: null, station_id: "s", mock: true },
          sync: { state: "signed_out", text: "未登录", tone: "muted", title: "未登录.", last_success_at: null },
        }),
      },
    });
    list = makeTaskList([]);
    renderPage();
    expect(await screen.findByText("未登录, 无法获取分配给你的任务")).toBeInTheDocument();
    // Unavailable but focusable, with the reason as its title.
    const login = screen.getByRole("button", { name: "登录" });
    expect(login).toHaveAttribute("aria-disabled", "true");
    expect(login).not.toBeDisabled();
    expect(login).toHaveAttribute("title", "账号平台尚未接入");
    expect(screen.queryByRole("button", { name: "同步" })).not.toBeInTheDocument();
  });

  it("marks the primary unavailable while the backend is unreachable", async () => {
    renderPage();
    await screen.findByRole("heading", { name: "抓取水杯放入托盘", level: 2 });
    act(() => useAppStore.setState({ connection: "reconnecting" }));
    const primary = screen.getByRole("button", { name: "去采集" });
    expect(primary).toHaveAttribute("aria-disabled", "true");
    expect(primary).not.toBeDisabled();
    expect(screen.getByText("后端连接中断, 正在重连…")).toBeInTheDocument();
  });

  it("opens the detail as a drawer on narrow screens and closes it with Escape", async () => {
    const mql = { matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    const original = window.matchMedia;
    window.matchMedia = vi.fn(() => mql) as unknown as typeof window.matchMedia;
    try {
      renderPage();
      const cards = await screen.findAllByRole("option");
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      fireEvent.click(cards[1]);
      const dialog = await screen.findByRole("dialog");
      expect(within(dialog).getByRole("heading", { name: "折叠毛巾" })).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      await waitFor(() => expect(screen.getAllByRole("option")[1]).toHaveFocus());
    } finally {
      window.matchMedia = original;
    }
  });

  it("does not render a detail title before the list loads", () => {
    http.fetchMyTasks.mockImplementation(() => new Promise(() => {}));
    renderPage();
    expect(detailTitle()).toHaveTextContent("任务详情");
    expect(screen.getByLabelText("正在获取任务…")).toHaveAttribute("aria-busy", "true");
  });

  it.each(["fold", "done"])("opens a narrow task link directly for %s", async (id) => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    renderPage(`/tasks/${id}`);
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(within(dialog).getByRole("heading", { level: 2, name: details[id].title })).toHaveFocus());
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(document.querySelector(".tk-col")).toHaveAttribute("inert");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    act(() => useAppStore.setState((state) => ({ snapshot: { ...state.snapshot!, tasks: { ...state.snapshot!.tasks!, rev: state.snapshot!.tasks!.rev + 1 } } })));
    await waitFor(() => expect(http.fetchMyTasks).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens the same narrow task again when returning from capture", async () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    renderPage("/tasks/fold", true);
    await screen.findByRole("heading", { name: "折叠毛巾", level: 2 });
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("link", { name: "测试采集入口" }));
    await waitFor(() => expect(path()).toBe("/capture"));
    fireEvent.click(screen.getByRole("link", { name: "测试任务链接" }));
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(within(dialog).getByRole("heading", { name: "折叠毛巾" })).toHaveFocus());
    expect(path()).toBe("/tasks/fold");
  });

  it("focuses the loaded title when a narrow task detail arrives after the list", async () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    let resolveDetail!: (value: { kind: "ok"; data: TaskDetailView }) => void;
    http.fetchTaskDetail.mockImplementation(() => new Promise((resolve) => { resolveDetail = resolve; }));
    renderPage("/tasks/fold");
    await screen.findByRole("dialog");
    await act(async () => resolveDetail({ kind: "ok", data: details.fold }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "折叠毛巾", level: 2 })).toHaveFocus());
  });

  it.each([false, true])("blocks trial while disconnected and restores it on reconnect (signed out %s)", async (signedOut) => {
    list = makeTaskList(signedOut ? [] : [done]);
    if (signedOut) {
      const snap = makeBaseSnapshot();
      useAppStore.setState({ snapshot: { ...snap, tasks: makeTasksSummary({ account: { state: "signed_out", account: null, station_id: "s", mock: true } }) } });
    }
    renderPage();
    const trial = await screen.findByRole("button", { name: "体验一段" });
    act(() => useAppStore.setState({ connection: "reconnecting" }));
    expect(trial).toHaveAttribute("aria-disabled", "true");
    expect(trial).toHaveAttribute("title", "后端连接中断, 正在重连…");
    expect(trial).not.toBeDisabled();
    trial.focus();
    expect(trial).toHaveFocus();
    fireEvent.click(trial);
    expect(store.sendCommand).not.toHaveBeenCalled();
    expect(path()).toBe("/tasks");
    act(() => useAppStore.setState({ connection: "connected" }));
    fireEvent.click(screen.getByRole("button", { name: "体验一段" }));
    await waitFor(() => expect(store.sendCommand).toHaveBeenCalledWith("trial_select", {}));
    await waitFor(() => expect(path()).toBe("/capture"));
  });

  it("blocks a cached report retry while disconnected and restores it on reconnect", async () => {
    details.pick = makeTaskDetail(pick, {
      batches: [{
        batch_id: "b1", name: "20261214-上午", current: false, live: false, started_at: "12-14 09:20", wearer: "李明", valid: 4,
        report: { state: "rejected", label: "平台拒收", tone: "err", title: "任务平台拒收.", report_id: "r1" },
        retry_enabled: true, data_href: null,
      }],
    });
    renderPage();
    const retry = await screen.findByRole("button", { name: "重新上报" });
    act(() => useAppStore.setState({ connection: "reconnecting" }));
    expect(retry).toHaveAttribute("aria-disabled", "true");
    expect(retry).toHaveAttribute("title", "后端连接中断, 正在重连…");
    expect(retry).not.toBeDisabled();
    retry.focus();
    expect(retry).toHaveFocus();
    fireEvent.click(retry);
    expect(http.retryTaskReport).not.toHaveBeenCalled();
    act(() => useAppStore.setState({ connection: "connected" }));
    fireEvent.click(screen.getByRole("button", { name: "重新上报" }));
    await waitFor(() => expect(http.retryTaskReport).toHaveBeenCalledWith("r1"));
  });

  it("renders newly completed tasks in the refreshed backend order", async () => {
    renderPage();
    await screen.findByRole("heading", { name: pick.title, level: 2 });
    const completedPick = makeTaskCard("pick", { ...pick, tab: "done", status: { id: "completed", label: "已采完" } });
    list = makeTaskList([done, fold, completedPick]);
    list.order.done = ["pick", "done"];
    list.order.all = ["fold", "pick", "done"];
    details.pick = makeTaskDetail(completedPick);
    act(() => useAppStore.setState((state) => ({ snapshot: { ...state.snapshot!, tasks: { ...state.snapshot!.tasks!, rev: state.snapshot!.tasks!.rev + 1 } } })));
    await waitFor(() => expect(path()).toBe("/tasks/fold"));
    fireEvent.click(screen.getByRole("tab", { name: /已完成/ }));
    await waitFor(() => expect(screen.getAllByRole("option").map((o) => o.getAttribute("data-task-id"))).toEqual(["pick", "done"]));
  });

  it("opens another explicit narrow task link without restoring the previous URL", async () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
    renderPage("/tasks/pick", true);
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("link", { name: "测试任务链接" }));
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(within(dialog).getByRole("heading", { name: "折叠毛巾" })).toHaveFocus());
    expect(path()).toBe("/tasks/fold");
  });
});
