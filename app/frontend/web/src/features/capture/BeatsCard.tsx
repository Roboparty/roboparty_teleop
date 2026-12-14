import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React from "react";
import type { CaptureStateView, FlowButtonView, KeyHint } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon, type IconName } from "../../shared/components/Icon";
import { isCapturing, keyboardKey, keysText, type RunCommand } from "./captureView";
import { useLiveElapsed } from "./hooks/useLiveElapsed";
import { MenuAction, Metric, MoreMenu, Section } from "./ui";

const LEAD_ICON: Record<string, { name: IconName; cls: string }> = {
  record_start: { name: "dot", cls: "ico--fill" },
  follow: { name: "play", cls: "ico--fill" },
  restore: { name: "undo", cls: "ico--lead" },
  stop_save: { name: "save", cls: "ico--lead" },
  refresh_status: { name: "refresh", cls: "ico--lead" },
  open_review: { name: "next", cls: "ico--lead" },
  wizard_open: { name: "next", cls: "ico--lead" },
};

/** Flow step each command advances, for showing its shortcut on the progress rail. */
const BEAT_OF: Record<string, number> = {
  follow: 0,
  record_start: 1,
  stop_save: 2,
  restore: 3,
};

const REFRESH_STATUS: FlowButtonView = { cmd: "refresh_status", label: "刷新状态", enabled: true };

function FlowButton({
  btn,
  secondary = false,
  restoreNote,
  onCommand,
}: {
  btn: FlowButtonView;
  secondary?: boolean;
  restoreNote: string;
  onCommand: RunCommand;
}): React.ReactElement {
  const busy = Boolean(btn.processing);
  const live = Boolean(btn.enabled) && !busy;
  const kbd = live ? keyboardKey(btn.keys) : undefined;
  const lead = btn.cmd ? LEAD_ICON[btn.cmd] : undefined;
  const title = [
    live && btn.keys?.length ? `快捷键: ${keysText(btn.keys)}` : "",
    btn.cmd === "restore" ? restoreNote : "",
    !btn.enabled ? btn.reason : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <Button
      variant={secondary ? "secondary" : btn.tone === "warn" ? "warn" : "primary"}
      size="xl"
      busy={busy}
      disabled={!btn.enabled}
      lead={lead && <Icon name={lead.name} className={lead.cls} />}
      aria-keyshortcuts={kbd}
      title={title || undefined}
      onClick={() => btn.cmd && onCommand(btn.cmd)}
    >
      {btn.label}
      {kbd && <kbd aria-hidden="true">{kbd}</kbd>}
    </Button>
  );
}

function SegmentMenu({
  capture,
  onCommand,
  onOpenChangeWearer,
}: {
  capture: CaptureStateView;
  onCommand: RunCommand;
  onOpenChangeWearer: () => void;
}): React.ReactElement {
  const { more } = capture;
  return (
    <MoreMenu label="更多段操作">
      <MenuAction
        label="一键收尾"
        hint={more.wrap_up.reason || "停止并保存 → 复原, 不等保存结果. 不等于停机, 紧急情况请用板端手柄"}
        disabled={!more.wrap_up.enabled}
        onSelect={() => onCommand("wrap_up")}
      />
      <MenuAction
        label={
          <>
            {more.recalib_label}
            {capture.device !== "pico" && (
              <>
                {" "}
                <kbd aria-hidden="true">C</kbd>
              </>
            )}
          </>
        }
        hint={more.recalibrate.reason || "重新标定后需重新核对预览. 该段 (如在录) 通常不合格"}
        disabled={!more.recalibrate.enabled}
        onSelect={() => onCommand("recalibrate")}
      />
      <MenuAction
        label="更换穿戴者"
        hint={more.change_wearer.reason || "更换后需重新标定并核对预览"}
        disabled={!more.change_wearer.enabled}
        onSelect={onOpenChangeWearer}
      />
      <MenuAction
        label="停止板端服务"
        hint={
          more.stop_board_services.reason ||
          "关闭板端 WBC 推理, 手柄, 灵巧手与采集会话 (需先退出遥操并确认机器人已支撑)"
        }
        disabled={!more.stop_board_services.enabled}
        onSelect={() => onCommand("board_services_stop")}
      />
    </MoreMenu>
  );
}

/** Tags the current recording moment; stays open for picking several tags in a row. */
function MarkMenu({ capture, onCommand }: { capture: CaptureStateView; onCommand: RunCommand }): React.ReactElement {
  const marked = capture.marked_tags || [];
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          className="btn btn--secondary btn--sm"
          disabled={!capture.mark_enabled}
          title="标记录制内当前时刻的异常"
        >
          <Icon name="flag" className="ico--sm" />
          标记异常
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="menu__pop" align="end" sideOffset={6} aria-label="标记异常">
          <DropdownMenu.Label className="menu__head">选择标签 (可连续多选)</DropdownMenu.Label>
          <DropdownMenu.Group className="chips" aria-label="异常标签 (可多选)">
            {capture.mark_tags.map((t) => {
              const on = marked.includes(t);
              return (
                <DropdownMenu.CheckboxItem
                  key={t}
                  className="chip"
                  checked={on}
                  onSelect={(ev) => {
                    ev.preventDefault();
                    onCommand("mark", { tag: t, off: on });
                  }}
                >
                  {t}
                </DropdownMenu.CheckboxItem>
              );
            })}
          </DropdownMenu.Group>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

function RecordTag({ capture, live }: { capture: CaptureStateView; live: boolean }): React.ReactElement {
  const saved = savedReview(capture);
  if (saved) {
    return saved.error ? (
      <span className="tag tag--err">{saved.error.title || "保存异常"}</span>
    ) : (
      <span className="tag tag--ok">
        <Icon name="check" className="ico--sm" />
        已保存
      </span>
    );
  }
  if (capture.result_unknown) return <span className="tag tag--warn">结果未知</span>;
  if (capture.rec_unknown) return <span className="tag tag--warn">状态未知</span>;
  if (capture.mode === "saving") return <span className="tag tag--primary">保存中</span>;
  if (live) {
    return (
      <span className="tag tag--rec">
        <i className="rec-dot" aria-hidden="true" />
        录制中
      </span>
    );
  }
  return <span className="tag">待录制</span>;
}

/** A just-saved segment whose review has not been opened yet. */
function savedReview(capture: CaptureStateView) {
  return !capture.seg && capture.review && !capture.review.opened ? capture.review : null;
}

export function BeatsCard({
  capture,
  onCommand,
  onOpenChangeWearer,
}: {
  capture: CaptureStateView;
  onCommand: RunCommand;
  onOpenChangeWearer: () => void;
}): React.ReactElement {
  const bt = capture.beats;
  const seg = capture.seg;
  const live = Boolean(isCapturing(capture) && seg?.session_id);
  const saved = savedReview(capture);
  const elapsedText = useLiveElapsed(seg?.elapsed_s ?? 0, seg?.elapsed_at_ms, Boolean(seg?.running));

  const done = capture.batch?.total ?? 0;
  const seq = seg ? seg.seq : done + 1;
  const isTrialSeg = seg ? seg.trial : Boolean(capture.batch && done === 0);
  const sessionId = seg?.session_id || saved?.session_id;

  const keysAt: Record<number, KeyHint[]> = {};
  if (!capture.result_unknown) {
    for (const b of [bt.primary, bt.alt]) {
      if (b?.cmd && b.cmd in BEAT_OF && b.enabled && !b.processing && b.keys?.length) keysAt[BEAT_OF[b.cmd]] = b.keys;
    }
  }

  // Footer buttons already spin while processing; the rail must not add a second spinner.
  const footerBusy = capture.result_unknown
    ? Boolean(bt.alt?.cmd === "restore" && bt.alt.processing)
    : Boolean(bt.primary?.processing || bt.alt?.processing);

  const actions: Array<{ btn: FlowButtonView; secondary?: boolean }> = capture.result_unknown
    ? [...(bt.alt?.cmd === "restore" ? [{ btn: bt.alt, secondary: true }] : []), { btn: REFRESH_STATUS }]
    : bt.primary
      ? [{ btn: bt.primary }, ...(bt.alt ? [{ btn: bt.alt, secondary: true }] : [])]
      : [];
  if (!capture.result_unknown && !bt.primary_first) actions.reverse();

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
          <SegmentMenu capture={capture} onCommand={onCommand} onOpenChangeWearer={onOpenChangeWearer} />
        </div>
      </header>

      <div className="panel__body">
        <Section
          icon="timer"
          title="录制"
          className={capture.rec_unknown || capture.result_unknown ? "is-stale" : undefined}
          aside={
            <div className="sec__aside">
              <RecordTag capture={capture} live={live} />
              {live && capture.mode !== "saving" && <MarkMenu capture={capture} onCommand={onCommand} />}
            </div>
          }
        >
          <div className="res-group res-group--rec">
            <Metric icon="hourglass" label="录制时长" tone={live && !capture.rec_unknown ? "rec" : undefined} tnum>
              <b>{live ? elapsedText : saved ? saved.duration_text : "—"}</b>
            </Metric>
            <Metric icon="hash" label="录制编号">
              {sessionId ? <span className="res__code">{sessionId}</span> : <span className="muted">开录后生成</span>}
            </Metric>
          </div>
        </Section>

        <Section icon="steps" title="流程进度">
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
        </Section>
      </div>

      <footer className="panel__foot">
        <div className={`flow-actions${bt.alt ? ` flow-actions--pair${bt.primary_first ? " flow-actions--lead" : ""}` : ""}`}>
          {actions.map(({ btn, secondary }) => (
            <FlowButton
              key={btn.cmd ?? btn.label}
              btn={btn}
              secondary={secondary}
              restoreNote={capture.restore_note}
              onCommand={onCommand}
            />
          ))}
        </div>
      </footer>
    </section>
  );
}
