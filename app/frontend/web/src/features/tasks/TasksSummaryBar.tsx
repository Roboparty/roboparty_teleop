import React from "react";
import type { TasksSummaryView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { CountBadge } from "../../shared/components/CountBadge";
import { Icon } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { FILTERS, type TaskFilter } from "./taskView";

const SYNC_PILL: Record<string, string> = { ok: "is-ok", warn: "is-warn", err: "is-err", muted: "" };

/** Overview bar: same layout bar as the capture batchbar (tasks/design.md §4). The status filters are the data page
 *  todo pills (data/design.md §3.1): `.sb-pill` + secondary-text name + fixed-width count badge, all three always
 *  shown so a changing count never moves them. Selected is the blue pill; a second click clears it. */
export function TasksSummaryBar({
  summary,
  syncBusy,
  filter,
  onFilter,
  onSync,
}: {
  summary: TasksSummaryView;
  syncBusy: boolean;
  filter: TaskFilter | null;
  onFilter: (filter: TaskFilter) => void;
  onSync: () => void;
}): React.ReactElement {
  const { counts, sync } = summary;
  const signedOut = summary.account.state === "signed_out";
  const syncing = syncBusy || sync.state === "syncing";

  return (
    <section className="cp-batchbar tk-summary" aria-label="我的任务概览">
      <h1 className="bb-title">我的任务</h1>
      {!signedOut && (
        <span className="tk-filters" role="group" aria-label="按状态筛选任务">
          {FILTERS.map((f) => {
            const on = filter === f.id;
            const n = f.count(counts);
            const warn = !on && n > 0 && f.warn(counts);
            return (
              <button
                key={f.id}
                type="button"
                className={cx("sb-pill", on ? "is-primary" : warn && "is-warn")}
                aria-pressed={on}
                title={`${f.title(counts)}. ${on ? "再次点击取消筛选" : "点击只看这些任务"}`}
                onClick={() => onFilter(f.id)}
              >
                <span className="k">{f.label}</span>
                <CountBadge n={n} tone={!n ? "" : warn ? "warn" : "primary"} />
              </button>
            );
          })}
        </span>
      )}
      <span className="bb-spacer" />
      <span className="tk-sync">
        <span className={cx("sb-pill", syncing ? "is-busy" : SYNC_PILL[sync.tone])} title={sync.title} role="status">
          <span className="sb-dot" aria-hidden="true" />
          <span className="v">{syncing ? "同步中…" : sync.text}</span>
        </span>
        {!signedOut && (
          <Button
            size="sm"
            busy={syncing}
            lead={<Icon name="refresh" className="ico--sm" />}
            title="立即从任务平台同步"
            onClick={onSync}
          >
            同步
          </Button>
        )}
      </span>
    </section>
  );
}
