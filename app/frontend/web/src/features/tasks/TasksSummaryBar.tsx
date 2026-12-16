import React from "react";
import type { TasksSummaryView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";

const SYNC_PILL: Record<string, string> = { ok: "is-ok", warn: "is-warn", err: "is-err", muted: "" };

export type SummaryJump = "todo" | "due_soon" | "overdue" | "report";

/** Overview bar: same layout bar as the capture batchbar (tasks/design.md §4). */
export function TasksSummaryBar({
  summary,
  syncBusy,
  onJump,
  onSync,
}: {
  summary: TasksSummaryView;
  syncBusy: boolean;
  onJump: (target: SummaryJump) => void;
  onSync: () => void;
}): React.ReactElement {
  const { counts, sync } = summary;
  const signedOut = summary.account.state === "signed_out";
  const syncing = syncBusy || sync.state === "syncing";

  const item = (target: SummaryJump, label: string, n: number, opts: { warn?: boolean; unit?: string; title?: string } = {}) => (
    <button
      key={target}
      type="button"
      className={cx("bb-item tk-count", opts.warn && "is-warn")}
      title={opts.title}
      onClick={() => onJump(target)}
    >
      <span className="bb-k">{label}</span>
      <span className="bb-v tnum">{n}</span>
      {opts.unit && <span className="bb-k">{opts.unit}</span>}
    </button>
  );

  return (
    <section className="cp-batchbar tk-summary" aria-label="我的任务概览">
      <h1 className="bb-title">我的任务</h1>
      {!signedOut && (
        <>
          {item("todo", "待采集", counts.todo)}
          {counts.due_soon > 0 && item("due_soon", "今明截止", counts.due_soon, { warn: true })}
          {counts.overdue > 0 && item("overdue", "已逾期", counts.overdue, { warn: true })}
          {counts.pending_reports > 0 &&
            item("report", "待上报", counts.pending_reports, {
              unit: "批",
              warn: counts.report_issue,
              title: counts.report_issue ? "有批次上报失败或被平台拒收" : "批次结束后排队上报任务平台",
            })}
        </>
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
