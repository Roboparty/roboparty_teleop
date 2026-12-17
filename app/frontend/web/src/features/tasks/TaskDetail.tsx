import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { TaskDetailView, TaskRequirementView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon, type IconName } from "../../shared/components/Icon";
import { cx } from "../../shared/lib/cx";
import { Metric, Section } from "../capture/ui";
import { TaskProgressBar } from "./TaskProgressBar";
import { TaskTag } from "./TaskList";
import { REPORT_TONE } from "./taskView";

const REQ_ICON: Record<TaskRequirementView["key"], IconName> = {
  code: "hash",
  device: "mocap",
  hands: "hand",
  max_sec: "timer",
  scene: "mapPin",
  due: "calendar",
  priority: "flag",
  assigned_by: "user",
  assigned_at: "clock",
};

const REF_ICON: Record<string, IconName> = { video: "video", image: "image", doc: "fileText", link: "fileText" };

export interface DetailActions {
  /** Why write actions are unavailable for reasons the backend cannot see (connection). */
  blockedReason: string | null;
  busy: boolean;
  error: string | null;
  retryBusy: string | null;
  retryError: string | null;
  isOperator: boolean;
  drawer: boolean;
  onPrimary: () => void;
  onSecondary: () => void;
  onRetry: (reportId: string) => void;
  onClose: () => void;
}

/** Copy button for the recording code: the capture batchbar's `.bb-copy`. */
function CopyCode({ code }: { code: string }): React.ReactElement {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);
  return (
    <button
      type="button"
      className="bb-copy"
      title={copied ? "已复制" : "复制录制代号"}
      aria-label={copied ? "已复制录制代号" : "复制录制代号"}
      onClick={() => {
        void navigator.clipboard?.writeText(code).catch(() => {});
        setCopied(true);
      }}
    >
      <Icon name={copied ? "check" : "copy"} className="ico--sm" />
    </button>
  );
}

export function TaskDetail({
  detail,
  titleRef,
  actions,
}: {
  detail: TaskDetailView;
  titleRef: React.RefObject<HTMLHeadingElement | null>;
  actions: DetailActions;
}): React.ReactElement {
  const d = detail;
  const p = d.progress;
  const pr = d.primary;
  const enabled = pr.enabled && !actions.blockedReason;
  const reason = actions.blockedReason ?? (pr.enabled ? actions.error : pr.reason ?? null);
  const isError = Boolean(actions.error && pr.enabled && !actions.blockedReason);
  const tags = [{ id: `status-${d.status.id}`, label: d.status.label, tone: d.status.id === "completed" ? "ok" : "neutral" }, ...d.flags.filter((f) => f.label !== d.status.label)];
  const done = d.status.id === "completed";

  return (
    <>
      {/* Same hero as the capture task cards: title + status tags, no sub line; only the round close
          button on the right (drawer). Code and assignment live in the requirement legend (design.md §6.1). */}
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h2 className="card__title" id="tk-detail-title" tabIndex={-1} ref={titleRef}>
            {d.title}
          </h2>
          {tags.map((f) => (
            <TaskTag key={f.id} label={f.label} tone={f.tone} />
          ))}
          {actions.drawer && (
            <>
              <span className="spacer" />
              <button type="button" className="head-btn" aria-label="关闭详情 (Esc)" title="关闭详情 (Esc)" onClick={actions.onClose}>
                <Icon name="close" />
              </button>
            </>
          )}
        </div>
      </header>

      <div className="panel__body" tabIndex={0} aria-label="任务详情内容">
        <Section
          icon="chart"
          title="进度"
          aside={done ? undefined : <span className="tag">剩余 {p.remaining} 段</span>}
        >
          {/* Written like the capture batchbar task progress: 已完成 24 / 60 段. */}
          <div className={cx("tk-prog", done && "is-ok")}>
            <span className="tk-prog__n tnum">
              已完成 <b>{p.done}</b> / {d.target} 段
            </span>
            <TaskProgressBar card={d} />
          </div>
          <div className="res-group">
            <Metric icon="database" label={d.progress_labels.platform} tnum>
              <b>{p.platform}</b> 段
            </Metric>
            <Metric icon="cloudUpload" label={d.progress_labels.pending} tone={p.pending && d.source === "platform" ? "warn" : undefined} tnum>
              <b>{p.pending}</b> 段
            </Metric>
            <Metric icon="film" label="当前批次" tnum>
              <b>{p.current}</b> 段
            </Metric>
            {p.rejected > 0 && (
              <Metric icon="alert" label="上报未成功" tone="err" tnum>
                <b>{p.rejected}</b> 段
              </Metric>
            )}
          </div>
          <p className="help">{d.progress_help}</p>
        </Section>

        {/* Stale cache: warning section icon + tag, like the capture recording section's 状态未知. */}
        <Section
          icon="clipboard"
          title="任务要求"
          className={d.stale ? "is-stale" : undefined}
          aside={
            d.stale ? (
              <span className="tag tag--warn" title="任务信息超过 24 小时未更新, 要求可能已在平台修改. 请尽快恢复网络或联系采集负责人确认.">
                可能已更新
              </span>
            ) : undefined
          }
        >
          <div className="res-group tk-res-3">
            {d.requirements.map((r) =>
              r.key === "code" ? (
                <div key={r.key} className="res">
                  <span className="res__ico" aria-hidden="true">
                    <Icon name={REQ_ICON.code} />
                  </span>
                  <span className="res__txt">
                    <span className="res__k">{r.label}</span>
                    <span className="res__v res__code" title={r.value}>
                      {r.value}
                    </span>
                  </span>
                  <CopyCode code={r.value} />
                </div>
              ) : (
                <Metric key={r.key} icon={r.key === "device" && r.value_id === "pico" ? "headset" : REQ_ICON[r.key]} label={r.label} tone={r.tone ?? undefined}>
                  <span title={r.value}>{r.value}</span>
                  {r.extra && <span className="res__k"> {r.extra}</span>}
                </Metric>
              ),
            )}
          </div>
        </Section>

        <Section icon="fileText" title="任务指令">
          <div className="ios-group tk-text">{d.instruction || <span className="muted">平台未提供任务指令.</span>}</div>
        </Section>

        {d.references.length > 0 && (
          <Section icon="paperclip" title="参考资料">
            <div className="ios-group">
              {d.references.map((r) =>
                d.references_offline ? (
                  <span key={r.url} className="ios-row tk-ref is-disabled" aria-disabled="true" title="离线, 恢复网络后可打开">
                    <Icon name={REF_ICON[r.kind] ?? "fileText"} />
                    <span className="tk-ref__name">{r.name}</span>
                    <span className="ios-hint">{r.host}</span>
                  </span>
                ) : (
                  <a key={r.url} className="ios-row tk-ref" href={r.url} target="_blank" rel="noopener noreferrer" title="在新标签页打开">
                    <Icon name={REF_ICON[r.kind] ?? "fileText"} />
                    <span className="tk-ref__name">{r.name}</span>
                    <span className="ios-hint">{r.host}</span>
                  </a>
                ),
              )}
            </div>
          </Section>
        )}

        {d.note && (
          <Section icon="message" title="备注">
            <div className="ios-group tk-text">{d.note}</div>
          </Section>
        )}

        <Section icon="history" title="本机采集记录">
          {d.batches.length ? (
            <div className="ios-group tk-table-wrap">
              <table className="tk-table">
                <thead>
                  <tr>
                    <th>批次</th>
                    <th>开始时间</th>
                    <th>穿戴者</th>
                    <th className="num">有效段</th>
                    <th>上报状态</th>
                    <th>
                      <span className="sr-only">操作</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {d.batches.map((b) => {
                    const sending = Boolean(b.report.report_id) && actions.retryBusy === b.report.report_id;
                    const busy = sending || b.report.state === "sending";
                    return (
                      <tr key={b.batch_id}>
                        <td>
                          {b.name}
                          {b.current && <span className="tag tag--primary tk-cur-tag">当前</span>}
                        </td>
                        <td className="tnum">{b.started_at}</td>
                        <td>{b.wearer}</td>
                        <td className="num tnum">
                          {b.valid}
                          {b.live && <span className="help tk-live"> (进行中)</span>}
                        </td>
                        <td>
                          {/* Dot + text, like the capture device status; sending shows a spinner. */}
                          <span className={cx("tk-report", busy ? "is-busy" : REPORT_TONE[b.report.tone])} title={b.report.title ?? undefined}>
                            {busy ? <span className="spin" aria-hidden="true" /> : <span className="sb-dot" aria-hidden="true" />}
                            {sending ? "上报中…" : b.report.label}
                          </span>
                        </td>
                        <td className="tk-table__act">
                          {/* Row actions like the data page: the action is a small secondary button, the jump a link.
                              The backend enables retry for the operator only (retry_enabled). */}
                          <span className="tk-table__acts">
                            {b.report.state === "rejected" && b.report.report_id && (
                              <Button
                                size="sm"
                                disabled={Boolean(actions.retryBusy)}
                                unavailable={Boolean(actions.blockedReason) || !b.retry_enabled}
                                title={actions.blockedReason ?? (b.retry_enabled ? undefined : "只读观看: 接管操作后可重新上报")}
                                onClick={() => actions.onRetry(b.report.report_id!)}
                              >
                                重新上报
                              </Button>
                            )}
                            {b.data_href && (
                              <Link className="btn btn--link" to={b.data_href}>
                                在数据页查看
                              </Link>
                            )}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="help">本机还没有采集过这个任务.</p>
          )}
          {actions.retryError && (
            <p className="reason is-err" role="alert">
              <Icon name="alert" className="ico--sm" />
              <span>{actions.retryError}</span>
            </p>
          )}
        </Section>
      </div>

      <footer className="panel__foot">
        {reason && (
          <p className={cx("reason", isError && "is-err")} id="tk-primary-reason" role={isError ? "alert" : undefined}>
            <Icon name={isError ? "alert" : "info"} className="ico--sm" />
            <span>{reason}</span>
          </p>
        )}
        {/* Like the capture flow footer: the primary label is always the action; when blocked it stays focusable
            (aria-disabled) with the reason above it, and is disabled only while the command runs. A secondary entry
            sits beside it (flow-actions--pair, secondary left, primary right). */}
        <div className={cx("flow-actions", pr.secondary && "flow-actions--pair")}>
          {pr.secondary && (
            <Button size="xl" onClick={actions.onSecondary}>
              {pr.secondary.label}
            </Button>
          )}
          <Button
            variant="primary"
            size="xl"
            busy={actions.busy}
            unavailable={!enabled}
            title={reason ?? undefined}
            aria-describedby={reason ? "tk-primary-reason" : undefined}
            lead={<Icon name="next" className="ico--lead" />}
            onClick={actions.onPrimary}
          >
            {pr.label}
          </Button>
        </div>
      </footer>
    </>
  );
}
