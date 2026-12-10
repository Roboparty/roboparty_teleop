import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useEffect, useRef, useState } from "react";
import type { CaptureStateView, FlowButtonView, KeyHint } from "../../shared/api/generated/ws-stream";
import { Icon, type IconName } from "../../shared/components/Icon";
import { useLiveElapsed } from "./useLiveElapsed";

const LEAD_ICON: Record<string, { name: IconName; cls: string }> = {
  record_start: { name: "dot", cls: "ico--fill" },
  follow: { name: "play", cls: "ico--fill" },
  restore: { name: "undo", cls: "ico--lead" },
  stop_save: { name: "save", cls: "ico--lead" },
  refresh_status: { name: "refresh", cls: "ico--lead" },
  open_review: { name: "next", cls: "ico--lead" },
  wizard_open: { name: "next", cls: "ico--lead" },
};

const BEAT_OF: Record<string, number> = {
  follow: 0,
  record_start: 1,
  stop_save: 2,
  restore: 3,
};

function keysText(keys: KeyHint[] | undefined): string {
  return (keys || []).map((k) => `${k.dev} ${k.key}`).join(" / ");
}

function FlowButton({
  btn,
  secondary = false,
  onCommand,
}: {
  btn: FlowButtonView;
  secondary?: boolean;
  onCommand: (cmd: string) => void;
}): React.ReactElement {
  const busy = Boolean(btn.processing);
  const live = Boolean(btn.enabled) && !busy;
  const kbd = live ? btn.keys?.find((k) => k.dev === "键盘")?.key : undefined;
  const lead = btn.cmd ? LEAD_ICON[btn.cmd] : undefined;
  const kind = btn.tone === "warn" && !secondary ? "btn--warn" : secondary ? "btn--secondary" : "btn--primary";
  const kt = live && btn.keys?.length ? keysText(btn.keys) : "";
  const describedBy = [
    !btn.enabled && btn.reason ? "beats-reason" : "",
    live && btn.cmd === "restore" ? "beats-restore-note" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <button
      type="button"
      className={`btn ${kind} btn--xl btn--center${busy ? " is-busy" : ""}`}
      disabled={!btn.enabled || busy}
      aria-describedby={describedBy || undefined}
      aria-keyshortcuts={kbd}
      title={kt ? `快捷键: ${kt}` : undefined}
      onClick={() => btn.cmd && onCommand(btn.cmd)}
    >
      <span className="btn__label">
        {busy ? (
          <span className="spin" aria-hidden="true" />
        ) : lead ? (
          <Icon name={lead.name} className={lead.cls} />
        ) : null}
        {btn.label}
        {kbd && <kbd aria-hidden="true">{kbd}</kbd>}
      </span>
    </button>
  );
}

export function BeatsCard({
  capture,
  onCommand,
  onOpenChangeWearer,
}: {
  capture: CaptureStateView;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
  onOpenChangeWearer: () => void;
}): React.ReactElement {
  const [markOpen, setMarkOpen] = useState(false);
  const markBoxRef = useRef<HTMLDivElement | null>(null);

  const bt = capture.beats;
  const capturing = capture.mode === "capturing" || capture.mode === "saving";
  const seg = capture.seg;
  const live = Boolean(capturing && seg && seg.session_id);
  const saved = !seg && capture.review && !capture.review.opened ? capture.review : null;
  const savedOk = Boolean(saved && !saved.error);

  const elapsedText = useLiveElapsed(seg?.elapsed_s ?? 0, seg?.elapsed_at_ms, Boolean(seg?.running));

  useEffect(() => {
    if (!live || capture.mode === "saving") setMarkOpen(false);
  }, [live, capture.mode]);

  useEffect(() => {
    if (!markOpen) return;
    const onPointerDown = (ev: MouseEvent) => {
      if (markBoxRef.current && !markBoxRef.current.contains(ev.target as Node)) {
        setMarkOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setMarkOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [markOpen]);

  const seq = seg ? seg.seq : capture.batch ? (capture.batch.total ?? 0) + 1 : 1;
  const isTrialSeg = seg ? seg.trial : Boolean(capture.batch && (capture.batch.total ?? 0) === 0);

  const activeButtons = capture.result_unknown
    ? []
    : [bt.primary, bt.alt].filter(
        (p): p is FlowButtonView => Boolean(p && p.cmd && p.enabled && !p.processing && p.keys?.length),
      );
  const keysAt: Record<number, KeyHint[]> = {};
  for (const b of activeButtons) {
    if (b.cmd && b.cmd in BEAT_OF && b.keys) {
      keysAt[BEAT_OF[b.cmd]] = b.keys;
    }
  }

  const restoreShown = [bt.primary, bt.alt].some(
    (p) => Boolean(p && p.cmd === "restore" && p.enabled && !p.processing),
  );
  const reason = !capture.result_unknown && bt.primary && !bt.primary.enabled ? bt.primary.reason : null;
  const footerBusy = capture.result_unknown
    ? Boolean(bt.alt?.cmd === "restore" && bt.alt.processing)
    : Boolean(bt.primary?.processing || bt.alt?.processing);

  return (
    <section className="card panel panel--beats" aria-labelledby="beats-title">
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h3 className="card__title" id="beats-title">
            单段采集流程
          </h3>
          <span className="spacer" />
          <span className="tag tag--seg">第 {seq} 段</span>
          {isTrialSeg && (
            <span className="tag tag--seg tag--primary" title="每个批次的第一段默认为试采">
              试采
            </span>
          )}
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button type="button" className="head-btn" aria-label="更多段操作" title="更多段操作">
                <Icon name="more" />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu__pop" align="end" sideOffset={6} style={{ position: "static" }}>
                <DropdownMenu.Item
                  className="menu__item"
                  disabled={!capture.more.wrap_up.enabled}
                  onSelect={() => capture.more.wrap_up.enabled && onCommand("wrap_up")}
                >
                  <b>一键收尾</b>
                  <span>
                    {capture.more.wrap_up.reason ||
                      "停止并保存 → 复原, 不等保存结果. 不等于停机, 紧急情况请用板端手柄"}
                  </span>
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="menu__item"
                  disabled={!capture.more.recalibrate.enabled}
                  onSelect={() => capture.more.recalibrate.enabled && onCommand("recalibrate")}
                >
                  <b>
                    {capture.more.recalib_label}
                    {capture.device !== "pico" && (
                      <>
                        {" "}
                        <kbd aria-hidden="true">C</kbd>
                      </>
                    )}
                  </b>
                  <span>
                    {capture.more.recalibrate.reason || "重新标定后需重新核对预览. 该段 (如在录) 通常不合格"}
                  </span>
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="menu__item"
                  disabled={!capture.more.change_wearer.enabled}
                  onSelect={() => capture.more.change_wearer.enabled && onOpenChangeWearer()}
                >
                  <b>更换穿戴者</b>
                  <span>{capture.more.change_wearer.reason || "更换后需重新标定并核对预览"}</span>
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="menu__item"
                  disabled={!capture.more.stop_board_services.enabled}
                  onSelect={() => capture.more.stop_board_services.enabled && onCommand("board_services_stop")}
                >
                  <b>停止板端服务</b>
                  <span>
                    {capture.more.stop_board_services.reason ||
                      "关闭板端 WBC 推理, 手柄, 灵巧手与采集会话 (需先退出遥操并确认机器人已支撑)"}
                  </span>
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      </header>

      <div className="panel__body">
        {capture.result_unknown && (
          <div className="unknown-card" role="alert">
            <h4>
              <Icon name="alert" />
              结果未知
            </h4>
            <p>
              未能确认本次录制的状态. 请穿戴者保持站稳, 待板端状态确认后再继续.
            </p>
            <p className="help">不提供重试开录. 刷新后仍不确定时查看诊断.</p>
          </div>
        )}

        <section className={`sec${capture.rec_unknown ? " is-stale" : ""}`}>
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="timer" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">录制</h4>
            </div>
            <div className="sec__aside">
              {saved ? (
                savedOk ? (
                  <span className="tag tag--ok">
                    <Icon name="check" className="ico--sm" />
                    已保存
                  </span>
                ) : (
                  <span className="tag tag--err">{saved.error?.title || "保存异常"}</span>
                )
              ) : capture.rec_unknown ? (
                <span className="tag tag--warn">状态未知</span>
              ) : capture.mode === "saving" ? (
                <span className="tag tag--primary">保存中</span>
              ) : live ? (
                <span className="tag tag--rec">
                  <i className="rec-dot" aria-hidden="true" />
                  录制中
                </span>
              ) : (
                <span className="tag">待录制</span>
              )}

              {live && capture.mode !== "saving" && (
                <div className="menu" ref={markBoxRef}>
                  <button
                    type="button"
                    className="btn btn--secondary btn--sm"
                    aria-haspopup="dialog"
                    aria-expanded={markOpen}
                    disabled={!capture.mark_enabled}
                    title="标记录制内当前时刻的异常"
                    onClick={() => setMarkOpen((o) => !o)}
                  >
                    <Icon name="flag" className="ico--sm" />
                    标记异常
                  </button>
                  {markOpen && (
                    <div className="menu__pop" role="dialog" aria-label="标记异常">
                      <p className="menu__head">选择标签 (可连续多选)</p>
                      <div className="chips" role="group" aria-label="异常标签 (可多选)">
                        {capture.mark_tags.map((t) => {
                          const pressed = (capture.marked_tags || []).includes(t);
                          return (
                            <button
                              key={t}
                              type="button"
                              className="chip"
                              aria-pressed={pressed}
                              onClick={() => onCommand("mark", { tag: t, off: pressed })}
                            >
                              {t}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </header>

          <div className="sec__body">
            <div className="res-group res-group--rec">
              <div className={`res${live && !capture.rec_unknown ? " is-rec" : ""}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="hourglass" />
                </span>
                <span className="res__txt">
                  <span className="res__k">录制时长</span>
                  <span className="res__v tnum">
                    <b>{live ? elapsedText : saved ? saved.duration_text : "—"}</b>
                  </span>
                </span>
              </div>
              <div className="res">
                <span className="res__ico" aria-hidden="true">
                  <Icon name="hash" />
                </span>
                <span className="res__txt">
                  <span className="res__k">录制编号</span>
                  <span className="res__v">
                    {seg?.session_id ? (
                      <span className="res__code">{seg.session_id}</span>
                    ) : saved ? (
                      <span className="res__code">{saved.session_id}</span>
                    ) : (
                      <span className="muted">开录后生成</span>
                    )}
                  </span>
                </span>
              </div>
            </div>
            {capture.rec_unknown && (
              <div className="sec-alert">
                <Icon name="alert" className="ico--sm" />
                <span>板端可能仍在录制</span>
              </div>
            )}
          </div>
        </section>

        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="steps" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">流程进度</h4>
            </div>
          </header>
          <div className="sec__body">
            <ol className={`beats${capture.rec_unknown ? " is-gray" : ""}`} aria-label="流程进度">
              {bt.steps.map((st, i) => (
                <li
                  key={st.n}
                  className={`beat beat--${st.state}${st.tone ? ` beat--${st.tone}` : ""}`}
                  aria-current={st.state === "active" || st.state === "processing" ? "step" : undefined}
                >
                  <span className="beat__dot" aria-hidden="true">
                    {st.state === "done" ? (
                      <Icon name="check" className="ico--sm" />
                    ) : st.state === "processing" && !footerBusy ? (
                      <span className="spin" aria-hidden="true" />
                    ) : st.state === "active" ? null : (
                      st.n
                    )}
                  </span>
                  <span className="beat__label">{st.label}</span>
                  <span className="beat__meta">
                    <span>{st.meta || (st.state === "next" ? "下一步" : "")}</span>
                    {keysAt[i] && (
                      <span className="beat__keys" aria-label={`快捷键 ${keysText(keysAt[i])}`}>
                        {keysAt[i].map((k) => (
                          <kbd key={`${k.dev}-${k.key}`}>
                            {k.dev} {k.key}
                          </kbd>
                        ))}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ol>

            {bt.note && (
              <p
                className={`panel-note${capture.rec_unknown || bt.note_warn || /恢复/.test(bt.note) ? " is-warn" : ""}`}
              >
                <Icon name="info" className="ico--sm" />
                <span>{bt.note}</span>
              </p>
            )}
            {reason && (
              <p className="panel-note is-muted" id="beats-reason">
                <Icon name="info" className="ico--sm" />
                <span>{reason}</span>
              </p>
            )}
            {restoreShown && (
              <p className="panel-note is-muted" id="beats-restore-note">
                <Icon name="shield" className="ico--sm" />
                <span>{capture.restore_note}</span>
              </p>
            )}
          </div>
        </section>
      </div>

      <footer className="panel__foot">
        <div
          className={`flow-actions${bt.alt ? ` flow-actions--pair${bt.primary_first ? " flow-actions--lead" : ""}` : ""}`}
        >
          {capture.result_unknown ? (
            <>
              {bt.alt && bt.alt.cmd === "restore" && <FlowButton btn={bt.alt} secondary onCommand={onCommand} />}
              <FlowButton
                btn={{ cmd: "refresh_status", label: "刷新状态", enabled: true }}
                onCommand={onCommand}
              />
            </>
          ) : bt.primary ? (
            bt.primary_first ? (
              <>
                <FlowButton btn={bt.primary} onCommand={onCommand} />
                {bt.alt && <FlowButton btn={bt.alt} secondary onCommand={onCommand} />}
              </>
            ) : (
              <>
                {bt.alt && <FlowButton btn={bt.alt} secondary onCommand={onCommand} />}
                <FlowButton btn={bt.primary} onCommand={onCommand} />
              </>
            )
          ) : null}
        </div>
      </footer>
    </section>
  );
}
