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
  device: "mocap",
  hands: "hand",
  max_sec: "timer",
  scene: "mapPin",
  due: "calendar",
  priority: "flag",
};

const REF_ICON: Record<string, IconName> = { video: "video", image: "image", doc: "fileText", link: "fileText" };
const REPORT_ICON: Record<string, IconName> = { ok: "check", warn: "alert", err: "alert" };
const LEAD_ICON: Record<string, IconName> = { 去采集: "next", 回到采集: "next", 已采完: "check" };

export interface DetailActions {
  /** Why the primary action is unavailable for reasons the backend cannot see (connection). */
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
      className="tk-copy"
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

  return (
    <>
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h2 className="card__title" id="tk-detail-title" tabIndex={-1} ref={titleRef}>
            {d.title}
          </h2>
          {tags.map((f) => (
            <TaskTag key={f.id} label={f.label} tone={f.tone} />
          ))}
          <span className="spacer" />
          {pr.secondary && (
            <Button size="sm" onClick={actions.onSecondary}>
              {pr.secondary.label}
            </Button>
          )}
          {actions.drawer && (
            <button type="button" className="head-btn" aria-label="关闭详情" title="关闭 (Esc)" onClick={actions.onClose}>
              <Icon name="close" />
            </button>
          )}
        </div>
        <p className="panel-hero__sub">
          <span className="tk-code">{d.code}</span>
          <CopyCode code={d.code} />
          {d.assigned_by && (
            <>
              <span aria-hidden="true">·</span>
              <span>{d.assigned_by}分配</span>
            </>
          )}
          <span aria-hidden="true">·</span>
          <span className="tnum">{d.assigned_at}</span>
          {d.stale && (
            <>
              <span aria-hidden="true">·</span>
              <span className="tk-warn-text">任务要求可能已在平台更新</span>
            </>
          )}
        </p>
      </header>

      <div className="panel__body" tabIndex={0} aria-label="任务详情内容">
        <Section
          icon="chart"
          title="进度"
          aside={
            d.status.id === "completed" ? (
              <span className="tag tag--ok">已采完</span>
            ) : (
              <span className="tag">剩余 {p.remaining} 段</span>
            )
          }
        >
          <div className="tk-prog">
            <span className="tk-prog__n tnum">
              {p.done} / {d.target}
              <small>段</small>
            </span>
            <TaskProgressBar card={d} large />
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

        <Section icon="clipboard" title="任务要求">
          <div className="res-group tk-res-3">
            {d.requirements.map((r) => (
              <Metric key={r.key} icon={r.key === "device" && r.value_id === "pico" ? "headset" : REQ_ICON[r.key]} label={r.label} tone={r.tone ?? undefined}>
                <span title={r.value}>{r.value}</span>
                {r.extra && <span className="res__k"> {r.extra}</span>}
              </Metric>
            ))}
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
                    const icon = REPORT_ICON[b.report.tone];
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
                          <span className={cx("tk-report", REPORT_TONE[b.report.tone])} title={b.report.title ?? undefined}>
                            {busy ? <span className="spin" aria-hidden="true" /> : icon ? <Icon name={icon} className="ico--sm" /> : null}
                            {sending ? "上报中…" : b.report.label}
                          </span>
                        </td>
                        <td className="tk-table__act">
                          {b.report.state === "rejected" && b.report.report_id && (
                            <button
                              type="button"
                              className="btn btn--link"
                              disabled={!b.retry_enabled || Boolean(actions.retryBusy)}
                              title={actions.isOperator ? undefined : "只读观看: 接管操作后可重新上报"}
                              onClick={() => actions.onRetry(b.report.report_id!)}
                            >
                              重新上报
                            </button>
                          )}
                          {b.data_href && (
                            <Link className="btn btn--link" to={b.data_href}>
                              在数据页查看
                            </Link>
                          )}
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
        <Button
          variant="primary"
          size="xl"
          busy={actions.busy}
          disabled={!enabled}
          title={reason ?? undefined}
          aria-describedby={reason ? "tk-primary-reason" : undefined}
          lead={<Icon name={LEAD_ICON[pr.label] ?? "lock"} className="ico--lead" />}
          onClick={actions.onPrimary}
        >
          {pr.label}
        </Button>
      </footer>
    </>
  );
}
