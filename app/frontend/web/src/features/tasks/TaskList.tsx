import React, { useEffect, useRef } from "react";
import type { TaskCardView, TaskListView } from "../../shared/api/generated/ws-stream";
import { CountBadge } from "../../shared/components/CountBadge";
import { Icon, type IconName } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { TaskProgressBar } from "./TaskProgressBar";
import { FLAG_TAG, TABS, filterLabel, type TaskFilter, type TaskTab } from "./taskView";

export function TaskTag({ label, tone }: { label: string; tone: string }): React.ReactElement {
  return <span className={cx("tag", FLAG_TAG[tone])}>{label}</span>;
}

/** Empty state like the data page (.dp-empty, tasks/design.md §5.5): 32 px line icon + 18 px / 600 title + help + actions. */
export function EmptyState({
  icon,
  title,
  help,
  children,
}: {
  icon?: IconName;
  title: string;
  help?: string;
  children?: React.ReactNode;
}): React.ReactElement {
  return (
    <div className="tk-empty">
      {icon && <Icon name={icon} className="ico--xl" />}
      <h3>{title}</h3>
      {help && <p className="help">{help}</p>}
      {children && <div className="tk-empty__acts">{children}</div>}
    </div>
  );
}

function TaskItem({
  card,
  selected,
  onPick,
  onKeyDown,
}: {
  card: TaskCardView;
  selected: boolean;
  onPick: (id: string) => void;
  onKeyDown: (ev: React.KeyboardEvent<HTMLLIElement>) => void;
}): React.ReactElement {
  const p = card.progress;
  const done = card.status.id === "completed";
  // No current-batch side bar: the 当前批次 tag says it (capture/design.md §7.5).
  const muted = ["paused", "cancelled", "completed"].includes(card.status.id);
  return (
    <li
      id={`tk-opt-${card.id}`}
      role="option"
      aria-selected={selected}
      tabIndex={selected ? 0 : -1}
      data-task-id={card.id}
      className={cx("tk-item", selected && "is-selected", muted && "is-muted")}
      onClick={() => onPick(card.id)}
      onKeyDown={onKeyDown}
    >
      <div className="tk-item__row">
        <span className="tk-item__title" title={card.title}>
          {card.title}
        </span>
        <span className="tk-item__tags">
          {card.flags.slice(0, 2).map((f) => (
            <TaskTag key={f.id} label={f.label} tone={f.tone} />
          ))}
        </span>
      </div>
      <div className="tk-item__meta">
        <span className="res__code">{card.code}</span>
        {card.due && (
          <>
            <span aria-hidden="true">·</span>
            <span className={card.due.overdue ? "tk-warn-text" : undefined}>截止 {card.due.short}</span>
          </>
        )}
        {card.assigned_by && (
          <>
            <span aria-hidden="true">·</span>
            <span>{card.assigned_by}分配</span>
          </>
        )}
      </div>
      <div className="tk-item__progress">
        <TaskProgressBar card={card} />
        <span className="tk-item__nums">
          {done ? (
            // 已采完 is carried by the tag; the numbers alone here.
            <span className="tnum">{p.done} / {card.target} 段</span>
          ) : (
            <>
              <span className="tnum">{p.done} / {card.target} 段</span> · 剩余 <span className="tnum">{p.remaining}</span>
            </>
          )}
        </span>
      </div>
      <span className="sr-only">{card.status.label}</span>
    </li>
  );
}

export function TaskList({
  list,
  tab,
  counts,
  filter,
  input,
  query,
  items,
  selected,
  loadError,
  emptyAction,
  searchRef,
  onTab,
  onInput,
  onClearSearch,
  onClearFilters,
  onPick,
  onMove,
  onEnter,
  onRetryLoad,
}: {
  list: TaskListView | null;
  tab: TaskTab;
  counts: Record<TaskTab, number>;
  filter: TaskFilter | null;
  input: string;
  query: string;
  items: TaskCardView[];
  selected: string | null;
  loadError: string | null;
  emptyAction?: React.ReactNode;
  searchRef: React.RefObject<HTMLInputElement | null>;
  onTab: (tab: TaskTab) => void;
  onInput: (value: string) => void;
  onClearSearch: () => void;
  /** Clears the search and the status filter; the tab stays (data page "清除筛选"). */
  onClearFilters: () => void;
  onPick: (id: string) => void;
  onMove: (id: string) => void;
  onEnter: (id: string) => void;
  onRetryLoad: () => void;
}): React.ReactElement {
  const listRef = useRef<HTMLUListElement | null>(null);

  // Keep the selected card in view when selection moves by keyboard, search or a push.
  useEffect(() => {
    if (!selected) return;
    listRef.current?.querySelector<HTMLElement>(`[data-task-id="${CSS.escape(selected)}"]`)?.scrollIntoView({ block: "nearest" });
  }, [selected, items.length]);

  const onItemKey = (ev: React.KeyboardEvent<HTMLLIElement>) => {
    const i = items.findIndex((c) => c.id === selected);
    let next: TaskCardView | undefined;
    if (ev.key === "ArrowDown") next = items[Math.min(items.length - 1, i + 1)];
    else if (ev.key === "ArrowUp") next = items[Math.max(0, i - 1)];
    else if (ev.key === "Home") next = items[0];
    else if (ev.key === "End") next = items[items.length - 1];
    else if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      if (selected) onEnter(selected);
      return;
    }
    if (!next) return;
    ev.preventDefault();
    onMove(next.id);
  };

  let body: React.ReactNode;
  if (!list) {
    body = loadError ? (
      <EmptyState icon="alert" title="暂时无法获取任务" help={loadError}>
        <button type="button" className="btn btn--secondary" onClick={onRetryLoad}>
          重试
        </button>
        {emptyAction}
      </EmptyState>
    ) : (
      <ul className="tk-list" aria-busy="true" aria-label="正在获取任务…">
        {[0, 1, 2].map((i) => (
          <li key={i} className="tk-item tk-item--skeleton" aria-hidden="true" />
        ))}
      </ul>
    );
  } else if (!items.length) {
    const q = query.trim();
    const f = filterLabel(filter);
    const tabLabel = TABS.find((t) => t.id === tab)?.label ?? "";
    body = q || filter ? (
      // Like the data page: one "清除筛选" secondary button clears search and status filter; the tab stays.
      <EmptyState
        icon="search"
        title={q ? `没有匹配 "${q}" 的${f}任务` : `"${tabLabel}" 中没有${f}的任务`}
        help="调整标签页, 状态筛选或关键字后重试."
      >
        <button type="button" className="btn btn--secondary" onClick={onClearFilters}>
          清除筛选
        </button>
      </EmptyState>
    ) : (
      <EmptyState
        icon={tab === "done" ? "inbox" : "okCircle"}
        title={tab === "done" ? "还没有已完成的任务" : tab === "all" ? "暂无任务" : "暂无待采集任务"}
        help="新任务由采集负责人在任务平台分配, 同步后显示在这里."
      >
        {tab === "todo" ? emptyAction : null}
      </EmptyState>
    );
  } else {
    body = (
      <ul
        ref={listRef}
        className="tk-list"
        role="listbox"
        aria-label={filter ? `任务 (筛选: ${filterLabel(filter)})` : "任务"}
        aria-activedescendant={selected ? `tk-opt-${selected}` : undefined}
      >
        {items.map((c) => (
          <TaskItem key={c.id} card={c} selected={c.id === selected} onPick={onPick} onKeyDown={onItemKey} />
        ))}
      </ul>
    );
  }

  // Tabs like the data page: ← → move between them and keep focus on the selected one.
  const onTabKey = (ev: React.KeyboardEvent<HTMLDivElement>) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    const i = TABS.findIndex((t) => t.id === tab);
    const next = TABS[(i + (ev.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length].id;
    const group = ev.currentTarget;
    onTab(next);
    requestAnimationFrame(() => group.querySelector<HTMLElement>(`[data-tab="${next}"]`)?.focus());
  };

  return (
    <section className="card panel tk-list-card" aria-labelledby="tk-list-title">
      {/* Header: title + one-line note (data page list card), the small search with the / hint, and the data page
          tabs sitting on the header's bottom line (tasks/design.md §5.1). */}
      <header className="panel-hero tk-listhead">
        <div className="panel-hero__row">
          <h2 className="card__title" id="tk-list-title">
            任务列表
          </h2>
          <span className="help">按先做哪个排序 · 点击查看详情</span>
        </div>
        <label className="tk-search">
          <Icon name="search" className="ico--sm" />
          <span className="sr-only">搜索任务</span>
          <input
            ref={searchRef}
            id="tk-search"
            className="input input--sm"
            type="search"
            placeholder="搜索任务名 / 代号 / 分配人"
            autoComplete="off"
            aria-keyshortcuts="/"
            value={input}
            onChange={(ev) => onInput(ev.target.value)}
            onKeyDown={(ev) => {
              if (ev.key === "Escape" && input) {
                ev.preventDefault();
                ev.stopPropagation();
                onClearSearch();
              }
            }}
          />
          <kbd aria-hidden="true">/</kbd>
        </label>
        <div className="dp-tabs tk-tabs" role="tablist" aria-label="任务范围" onKeyDown={onTabKey}>
          {TABS.map((t) => {
            const on = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                className={cx("dp-tab", on && "is-on")}
                role="tab"
                aria-selected={on}
                tabIndex={on ? 0 : -1}
                data-tab={t.id}
                onClick={() => onTab(t.id)}
              >
                {t.label}
                <CountBadge n={counts[t.id]} />
              </button>
            );
          })}
        </div>
      </header>
      <div className="panel__body">{body}</div>
    </section>
  );
}
