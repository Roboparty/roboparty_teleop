import React, { useEffect, useRef } from "react";
import type { TaskCardView, TaskListView } from "../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../shared/a11y/radioGroup";
import { Icon } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { TaskProgressBar } from "./TaskProgressBar";
import { FLAG_TAG, TABS, filterLabel, type TaskFilter, type TaskTab } from "./taskView";

export function TaskTag({ label, tone }: { label: string; tone: string }): React.ReactElement {
  return <span className={cx("tag", FLAG_TAG[tone])}>{label}</span>;
}

/** Centered title + help + actions, no icon tile (tasks/design.md §5.5). */
export function EmptyState({
  title,
  help,
  children,
}: {
  title: string;
  help?: string;
  children?: React.ReactNode;
}): React.ReactElement {
  return (
    <div className="tk-empty">
      <p className="tk-empty__title">{title}</p>
      {help && <p className="help">{help}</p>}
      {children && <div className="tk-empty__actions">{children}</div>}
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
  onClearFilter,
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
  onClearFilter: () => void;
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
      <EmptyState title="暂时无法获取任务" help={loadError}>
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
      <EmptyState title={q ? `没有匹配 "${q}" 的${f}任务` : `"${tabLabel}" 中没有${f}的任务`}>
        {q && (
          <button type="button" className="btn btn--link" onClick={onClearSearch}>
            清除搜索
          </button>
        )}
        {filter && (
          <button type="button" className="btn btn--link" onClick={onClearFilter}>
            清除筛选
          </button>
        )}
      </EmptyState>
    ) : (
      <EmptyState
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

  return (
    <section className="card panel tk-list-card" aria-labelledby="tk-list-title">
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h2 className="card__title" id="tk-list-title">
            任务列表
          </h2>
          <span className="spacer" />
          <div className="lg-filter" role="radiogroup" aria-label="筛选" onKeyDown={handleRadioGroupKeyDown}>
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                className="chip"
                role="radio"
                aria-checked={tab === t.id}
                tabIndex={tab === t.id ? 0 : -1}
                onClick={() => onTab(t.id)}
              >
                {t.label} <span className="tnum">{counts[t.id]}</span>
              </button>
            ))}
          </div>
        </div>
        <label className="tk-search">
          <Icon name="search" className="ico--sm" />
          <span className="sr-only">搜索任务</span>
          <input
            ref={searchRef}
            id="tk-search"
            className="tk-search__input"
            type="search"
            placeholder="搜索任务名, 代号, 分配人"
            autoComplete="off"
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
        </label>
      </header>
      <div className="panel__body">{body}</div>
    </section>
  );
}
