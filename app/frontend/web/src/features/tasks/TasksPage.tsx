import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import "../capture/capture.css";
import "./tasks.css";
import { siblingsToInert, trapTab } from "../../shared/a11y/modalDrawer";
import { requestTaskSync, retryTaskReport } from "../../shared/api/http";
import { Button } from "../../shared/components/Button";
import { cx } from "../../shared/lib/cx";
import { useAppStore } from "../../shared/store/appStore";
import { TaskDetail } from "./TaskDetail";
import { EmptyState, TaskList } from "./TaskList";
import { TasksSummaryBar } from "./TasksSummaryBar";
import { filterTab, hasFlag, keepSelection, tabCounts, tabShowing, taskPath, visibleCards, type TaskFilter, type TaskTab } from "./taskView";
import { useMediaQuery } from "./useMediaQuery";
import { useTasksData } from "./useTasksData";

export const SEARCH_DEBOUNCE_MS = 200;
const DRAWER_QUERY = "(max-width: 1100px)";

/** The drawer covers the whole window (tasks/design.md §11), so the header and side nav are inert behind it too;
 *  the toast region stays live. */
function useModalDrawer(drawer: React.RefObject<HTMLElement | null>, open: boolean): void {
  useLayoutEffect(() => {
    const el = drawer.current;
    if (!open || !el) return;
    const inerted = siblingsToInert(el).filter((sib) => !sib.classList.contains("tk-scrim"));
    for (const sib of inerted) sib.inert = true;
    const root = document.documentElement;
    const overflow = root.style.overflow;
    root.style.overflow = "hidden";
    return () => {
      for (const sib of inerted) sib.inert = false;
      root.style.overflow = overflow;
    };
  }, [drawer, open]);
}

function isEditable(el: EventTarget | null): boolean {
  return el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
}

/** `/tasks` and `/tasks/:taskId` (tasks/design.md). Renders B11 views; decides nothing itself. */
export function TasksPage(): React.ReactElement {
  const params = useParams();
  const routeId = params.taskId ? decodeURIComponent(params.taskId) : null;
  const { pathname } = useLocation();
  const navigate = useNavigate();

  const summary = useAppStore((s) => s.snapshot?.tasks ?? null);
  const batchState = useAppStore((s) => s.snapshot?.capture?.batch?.state ?? null);
  const connected = useAppStore((s) => s.connection === "connected");
  const clientId = useAppStore((s) => s.clientId);
  const holder = useAppStore((s) => s.snapshot?.operator?.holder_id ?? null);
  const sendCommand = useAppStore((s) => s.sendCommand);
  const isOperator = holder === null || holder === clientId;

  const [tab, setTab] = useState<TaskTab>("todo");
  const [filter, setFilter] = useState<TaskFilter | null>(null);
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(routeId);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [busy, setBusy] = useState<"select" | "trial" | null>(null);
  const [error, setError] = useState<{ taskId: string; text: string } | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [retryBusy, setRetryBusy] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const narrow = useMediaQuery(DRAWER_QUERY);
  const drawer = narrow && drawerOpen && selected !== null;
  const searchRef = useRef<HTMLInputElement | null>(null);
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const listColRef = useRef<HTMLDivElement | null>(null);
  const detailRef = useRef<HTMLElement | null>(null);
  /** The path this page last wrote; any other path comes from outside and wins (design.md §5.1). */
  const syncedPath = useRef<string | null>(null);

  const { list, listError, detail, missingId } = useTasksData(selected, reloadKey);

  // Debounced search; cancelled by any explicit jump.
  useEffect(() => {
    if (input === query) return;
    const t = setTimeout(() => setQuery(input), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [input, query]);

  const resetSearch = useCallback(() => {
    setInput("");
    setQuery("");
  }, []);

  const items = useMemo(() => visibleCards(list, tab, query, filter), [list, tab, query, filter]);
  const counts = useMemo(() => tabCounts(list, filter), [list, filter]);

  // Selection follows the URL on outside navigation, otherwise the visible results.
  useEffect(() => {
    if (!list) return;
    if (pathname !== syncedPath.current) {
      syncedPath.current = pathname;
      const routed = routeId ? list.items.find((c) => c.id === routeId) : undefined;
      if (routeId && routed) {
        resetSearch();
        // An explicit task link wins over the status filter when the task does not carry it.
        setFilter((f) => (f && !hasFlag(routed, f) ? null : f));
        setTab((t) => tabShowing(list, routeId, t));
        setSelected(routeId);
        setDrawerOpen(narrow);
        return;
      }
    }
    setSelected((cur) => keepSelection(items, cur));
  }, [list, items, pathname, routeId, resetSearch, narrow]);

  useEffect(() => {
    if (!list) return;
    const target = taskPath(selected);
    if (pathname !== target && syncedPath.current === pathname) {
      syncedPath.current = target;
      navigate(target, { replace: true });
    }
  }, [list, selected, pathname, navigate]);

  // A task that vanished between list and detail (withdrawn): reselect from the list.
  useEffect(() => {
    if (missingId && missingId === selected) setSelected(keepSelection(items.filter((c) => c.id !== missingId), null));
  }, [missingId, selected, items]);

  useEffect(() => {
    if (!narrow) setDrawerOpen(false);
  }, [narrow]);

  const focusSelectedCard = useCallback(() => {
    requestAnimationFrame(() => {
      const root = listColRef.current;
      const el = root?.querySelector<HTMLElement>(".tk-item.is-selected") ?? root?.querySelector<HTMLElement>("#tk-search");
      el?.focus();
    });
  }, []);

  const closeDrawer = useCallback(() => {
    setDrawerOpen(false);
    focusSelectedCard();
  }, [focusSelectedCard]);

  useModalDrawer(detailRef, drawer);

  useEffect(() => {
    if (!drawer) return;
    const frame = requestAnimationFrame(() => titleRef.current?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [drawer, selected, detail?.id]);

  const pick = useCallback(
    (id: string) => {
      if (id !== selected) setError(null);
      setSelected(id);
      if (narrow) setDrawerOpen(true);
    },
    [selected, narrow],
  );

  const move = useCallback(
    (id: string) => {
      setError(null);
      setSelected(id);
      requestAnimationFrame(() =>
        listColRef.current?.querySelector<HTMLElement>(`[data-task-id="${CSS.escape(id)}"]`)?.focus(),
      );
    },
    [],
  );

  const enter = useCallback(
    (id: string) => {
      if (narrow) pick(id);
      else titleRef.current?.focus();
    },
    [narrow, pick],
  );

  const changeTab = useCallback((next: TaskTab) => {
    setTab(next);
    setError(null);
    setSelected(null);
  }, []);

  // Summary status filter (design.md §4.1): a second click clears it. Opening clears the search and stays on
  // 待采集 when every match is there, otherwise switches to 全部. The selection follows the visible result.
  const toggleFilter = useCallback(
    (next: TaskFilter | null) => {
      setError(null);
      const on = next !== null && next !== filter ? next : null;
      setFilter(on);
      if (on && list) {
        resetSearch();
        setTab(filterTab(list, on));
      }
    },
    [filter, list, resetSearch],
  );

  // Empty-result "清除筛选" (like the data page): clears search and status filter, keeps the tab.
  const clearFilters = useCallback(() => {
    setError(null);
    setFilter(null);
    resetSearch();
  }, [resetSearch]);

  // Page shortcuts: "/" focuses search; Esc closes the drawer (tasks/design.md §10).
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (drawer && ev.key === "Escape") {
        ev.preventDefault();
        closeDrawer();
        return;
      }
      if (drawer) return;
      if (ev.key === "/" && !isEditable(ev.target) && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        ev.preventDefault();
        searchRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawer, closeDrawer]);

  const runPrimary = async () => {
    if (!detail) return;
    const pr = detail.primary;
    if (pr.action === "goto_capture") {
      navigate("/capture");
      return;
    }
    if (pr.action !== "select" || !pr.enabled || busy) return;
    setBusy("select");
    setError(null);
    const res = await sendCommand("task_select", { taskId: detail.id, from: "tasks" });
    setBusy(null);
    if (res.ok) navigate("/capture");
    else setError({ taskId: detail.id, text: res.error || "选择任务失败, 请稍后重试." });
  };

  const runTrial = async () => {
    setBusy("trial");
    const res = await sendCommand("trial_select", {});
    setBusy(null);
    if (res.ok) navigate("/capture");
  };

  const runSync = async () => {
    setSyncBusy(true);
    await requestTaskSync();
    setSyncBusy(false);
  };

  const runRetry = async (reportId: string) => {
    if (!connected || !isOperator || retryBusy) return;
    setRetryBusy(reportId);
    setRetryError(null);
    const res = await retryTaskReport(reportId);
    setRetryBusy(null);
    if (res.kind === "error") setRetryError([res.detail.problem, res.detail.next_step].filter(Boolean).join(" "));
  };

  const signedOut = summary?.account.state === "signed_out";
  const trialReason = !connected
    ? "后端连接中断, 正在重连…"
    : !isOperator
      ? "只读观看: 接管操作后可体验一段"
      : batchState && batchState !== "draft"
        ? "请先结束当前批次"
        : null;
  // Unavailable: still focusable with the reason in the title; disabled only while a command is in progress.
  const trialButton = (
    <Button
      busy={busy === "trial"}
      disabled={busy !== null}
      unavailable={Boolean(trialReason)}
      title={trialReason ?? undefined}
      onClick={() => void runTrial()}
    >
      体验一段
    </Button>
  );

  if (!summary) {
    return (
      <main className="tk" aria-label="任务">
        <section className="card" role="status">
          <span className="spin" aria-hidden="true" /> 正在连接后端并加载任务…
        </section>
      </main>
    );
  }

  const noTodo = Boolean(list) && !query.trim() && !filter && tab === "todo" && items.length === 0;

  const detailBody = (() => {
    if (signedOut) {
      return (
        <div className="panel__body">
          <EmptyState icon="clipboard" title="登录后显示任务详情" />
        </div>
      );
    }
    if (detail) {
      return (
        <TaskDetail
          detail={detail}
          titleRef={titleRef}
          actions={{
            blockedReason: connected ? null : "后端连接中断, 正在重连…",
            busy: busy === "select",
            error: error && error.taskId === detail.id ? error.text : null,
            retryBusy,
            retryError,
            isOperator,
            drawer,
            onPrimary: () => void runPrimary(),
            onSecondary: () => navigate("/capture"),
            onRetry: (id) => void runRetry(id),
            onClose: closeDrawer,
          }}
        />
      );
    }
    return (
      <>
        <header className="panel-hero">
          <div className="panel-hero__row">
            <h2 className="card__title" id="tk-detail-title" tabIndex={-1} ref={titleRef}>
              任务详情
            </h2>
          </div>
        </header>
        <div className="panel__body">
          {noTodo && !narrow ? (
            // The list already says 暂无待采集任务; the detail only offers the trial (design.md §5.5).
            <EmptyState icon="film" title="想熟悉流程, 可以先体验一段" help="不绑定任务, 只录一段.">
              {trialButton}
            </EmptyState>
          ) : selected ? (
            <div className="tk-empty" role="status">
              <span className="spin" aria-hidden="true" /> 正在加载任务详情…
            </div>
          ) : (
            <EmptyState icon="clipboard" title={list ? "选择左侧的任务查看详情" : "正在获取任务…"} />
          )}
        </div>
      </>
    );
  })();

  return (
    <main className={cx("tk", drawer && "tk--drawer-open")} aria-label="任务">
      <div className="tk-top" inert={drawer || undefined}>
        <TasksSummaryBar summary={summary} syncBusy={syncBusy} filter={filter} onFilter={toggleFilter} onSync={() => void runSync()} />
      </div>
      <div className="tk-grid">
        <div className="tk-col" ref={listColRef} inert={drawer || undefined}>
          {signedOut ? (
            <section className="card panel tk-list-card" aria-labelledby="tk-list-title">
              <header className="panel-hero">
                <div className="panel-hero__row">
                  <h2 className="card__title" id="tk-list-title">
                    任务列表
                  </h2>
                </div>
              </header>
              <div className="panel__body">
                <EmptyState
                  icon="user"
                  title="未登录, 无法获取分配给你的任务"
                  help="登录由账号平台提供, 平台接入后在这里登录. 现场采集不依赖登录, 可以先体验一段."
                >
                  <Button variant="primary" unavailable title="账号平台尚未接入">
                    登录
                  </Button>
                  {trialButton}
                </EmptyState>
              </div>
            </section>
          ) : (
            <TaskList
              list={list}
              tab={tab}
              counts={counts}
              filter={filter}
              input={input}
              query={query}
              items={items}
              selected={selected}
              loadError={listError ? [listError.problem, listError.next_step].filter(Boolean).join(" ") : null}
              emptyAction={narrow || !list ? trialButton : null}
              searchRef={searchRef}
              onTab={changeTab}
              onInput={(v) => setInput(v)}
              onClearSearch={resetSearch}
              onClearFilters={clearFilters}
              onPick={pick}
              onMove={move}
              onEnter={enter}
              onRetryLoad={() => {
                setReloadKey((k) => k + 1);
                void runSync();
              }}
            />
          )}
        </div>
        {narrow && <div className="tk-scrim" hidden={!drawer} onClick={closeDrawer} />}
        <section
          ref={detailRef}
          className={cx("card panel panel--task tk-detail", drawer && "is-open")}
          aria-labelledby="tk-detail-title"
          role={drawer ? "dialog" : undefined}
          aria-modal={drawer || undefined}
          inert={narrow && !drawer ? true : undefined}
          onKeyDown={drawer ? trapTab : undefined}
        >
          {detailBody}
        </section>
      </div>
    </main>
  );
}
