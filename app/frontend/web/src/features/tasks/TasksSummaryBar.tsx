import React from "react";
import type { TasksSummaryView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { FILTERS, type TaskFilter } from "./taskView";

const SYNC_PILL: Record<string, string> = { ok: "is-ok", warn: "is-warn", err: "is-err", muted: "" };

/** Overview bar: same layout bar as the capture batchbar (tasks/design.md §4). The counts are status
 *  filters over the list, rendered as capture filter chips (`.chip[aria-pressed]`, a second click clears). */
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
  // Zero counts are hidden; the active filter stays visible (even at 0) so it can be cleared.
  const shown = signedOut ? [] : FILTERS.filter((f) => f.count(counts) > 0 || filter === f.id);

  return (
    <section className="cp-batchbar tk-summary" aria-label="我的任务概览">
      <h1 className="bb-title">我的任务</h1>
      {shown.length > 0 && (
        <span className="tk-filters" role="group" aria-label="按状态筛选任务">
          {shown.map((f) => {
            const on = filter === f.id;
            return (
              <button
                key={f.id}
                type="button"
                className={cx("chip", f.warn(counts) && "is-warn")}
                aria-pressed={on}
                title={`${f.title(counts)}. ${on ? "再点一次取消筛选" : "点击只看这些任务"}`}
                onClick={() => onFilter(f.id)}
              >
                {f.label} <span className="tnum">{f.count(counts)}</span>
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
