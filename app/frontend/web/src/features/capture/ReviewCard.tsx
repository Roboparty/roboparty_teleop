import React, { useEffect, useState } from "react";
import type { ReviewView } from "../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../shared/a11y/radioGroup";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import type { RunCommand } from "./captureView";
import { TextRow } from "./formRows";
import { MenuAction, Metric, MoreMenu, Section } from "./ui";

const COMPLETIONS = ["成功", "失败", "中断"] as const;

type Verdict = "accept" | "defer" | "redo";

function ReviewMenu({
  review,
  restoreNote,
  canConfirm,
  onCommand,
  onSubmit,
}: {
  review: ReviewView;
  restoreNote: string;
  canConfirm: boolean;
  onCommand: RunCommand;
  onSubmit: (verdict: Verdict) => void;
}): React.ReactElement {
  const { error, pending, trial_batch: trialBatch } = review;
  // The footer button spins for its own verdict; the menu spins for every other one.
  const menuPending = Boolean(pending && pending !== (error ? "redo" : "accept"));
  const deferHint = trialBatch ? "先结束体验, 之后在数据页补填验收信息" : "先进入下一段, 之后在数据页补填验收信息";
  const defer = <MenuAction label="稍后补记" hint={deferHint} onSelect={() => onSubmit("defer")} />;

  return (
    <MoreMenu
      label="更多处理方式"
      title={menuPending ? "处理中" : "更多处理方式"}
      disabled={Boolean(pending)}
      icon={menuPending ? <span className="spin" aria-hidden="true" /> : undefined}
    >
      {(review.robot_following || review.robot_restoring) && (
        <MenuAction
          label={
            <>
              {review.robot_restoring ? "复原中…" : "复原"} <kbd aria-hidden="true">X</kbd>
            </>
          }
          hint={review.robot_restoring ? "机器人正在复原中, 请等待目标回到站姿" : `让机器人回到站姿. ${restoreNote}`}
          disabled={Boolean(review.robot_restoring)}
          title={restoreNote}
          aria-keyshortcuts="X"
          onSelect={() => onCommand("restore")}
        />
      )}
      {error ? (
        <>
          <MenuAction
            label="仍然确认"
            hint={canConfirm ? `判断本段可用时, 按正常段确认并${trialBatch ? "结束体验" : "准备下一段"}` : "先选择任务完成情况后可确认"}
            disabled={!canConfirm}
            onSelect={() => onSubmit("accept")}
          />
          {defer}
        </>
      ) : (
        <>
          {defer}
          <MenuAction
            label="标记需重采"
            hint={trialBatch ? "本段不计入有效数据, 结束体验" : "本段不计入有效数据, 批次条待重采 +1"}
            onSelect={() => onSubmit("redo")}
          />
        </>
      )}
    </MoreMenu>
  );
}

export function ReviewCard({
  review,
  markTags,
  restoreNote,
  onCommand,
}: {
  review: ReviewView;
  markTags: string[];
  restoreNote: string;
  onCommand: RunCommand;
}): React.ReactElement {
  const marks = review.marks || [];
  const [completion, setCompletion] = useState<string | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [note, setNote] = useState("");

  // Each segment starts over from its in-recording marks.
  useEffect(() => {
    setCompletion(null);
    setTags(Array.from(new Set(marks.map((m) => m.tag))));
    setNote("");
  }, [review.session_id]);

  const { error: err, pending } = review;
  const canConfirm = Boolean(completion);
  const blocked = !err && !canConfirm;
  const missing = (review.missing_topics || []).length;
  const keptMarks = marks.filter((m) => tags.includes(m.tag));

  const submit = (verdict: Verdict) => onCommand(verdict, { completion, tags, marks: keptMarks, note: note.trim() });
  const toggleTag = (t: string) => setTags((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]));

  const tagTitle = (t: string, active: boolean) => {
    const at = marks.filter((m) => m.tag === t).map((m) => m.at);
    if (at.length === 0) return undefined;
    return active ? `来自录制内标记 (${at.join(", ")}), 取消后该标记不计入` : `录制内标记 (${at.join(", ")}) 已移除, 选中可恢复`;
  };

  return (
    <section className={`card panel review${err ? " review--error" : ""}`} aria-labelledby="rv-title">
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h3 className="card__title" id="rv-title">
            段验收
          </h3>
          <span className="spacer" />
          <span className="tag tag--seg">第 {review.seq} 段</span>
          {review.trial && (
            <span className="tag tag--seg tag--primary" title="每个批次的第一段默认为试采">
              试采
            </span>
          )}
          <ReviewMenu
            review={review}
            restoreNote={restoreNote}
            canConfirm={canConfirm}
            onCommand={onCommand}
            onSubmit={submit}
          />
        </div>
      </header>

      <div className="panel__body">
        <Section
          icon="shield"
          title="自动核对"
          aside={
            err ? (
              <span className="tag tag--err">有异常</span>
            ) : (
              <span className="tag tag--ok">
                <Icon name="check" className="ico--sm" />
                通过
              </span>
            )
          }
        >
          <div className="res-group rv-metrics">
            <Metric icon="timer" label="时长" tnum>
              <b>{review.duration_text}</b>
            </Metric>
            <Metric icon="save" label="结果" tone={review.result === "saved" ? "ok" : "err"}>
              {review.result === "saved" ? "已保存" : "不完整"}
            </Metric>
            <Metric icon="database" label="完整性" tone={review.counts_final ? "ok" : "err"}>
              {review.counts_final ? "正常" : "未完成"}
            </Metric>
            <Metric icon="radio" label="缺失话题" tone={missing === 0 ? "ok" : "err"}>
              {missing ? `${missing} 个` : "无"}
            </Metric>
          </div>
        </Section>

        <Section icon="clipboard" title="人工补充">
          <div className="rv-form">
            <div className="ios-group">
              <div className="ios-row">
                <span className="ios-row__k" id="rv-completion-k">
                  完成情况
                  <span className="req" aria-hidden="true">
                    *
                  </span>
                </span>
                <div
                  className="ios-seg"
                  role="radiogroup"
                  aria-labelledby="rv-completion-k"
                  aria-required="true"
                  onKeyDown={handleRadioGroupKeyDown}
                >
                  {COMPLETIONS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      className="ios-seg__opt"
                      role="radio"
                      aria-checked={completion === c}
                      tabIndex={(completion ?? COMPLETIONS[0]) === c ? 0 : -1}
                      onClick={() => setCompletion(c)}
                    >
                      {c}
                    </button>
                  ))}
                </div>
              </div>
              <div className="ios-row">
                <span className="ios-row__k">穿戴者</span>
                <span className="ios-row__v">{review.wearer}</span>
              </div>
            </div>

            <div className="ios-group">
              {keptMarks.length > 0 && (
                <div className="ios-row ios-row--top">
                  <span className="ios-row__k">录制内标记</span>
                  <ul className="rv-marks">
                    {keptMarks.map((m, i) => (
                      <li key={`${m.tag}-${i}`}>
                        <span className="t">{m.at}</span>
                        <b>{m.tag}</b>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <div className="ios-row ios-row--top">
                <span className="ios-row__k" id="rv-tags-k">
                  标签
                </span>
                <div className="chips ios-chips" role="group" aria-labelledby="rv-tags-k">
                  {markTags.map((t) => {
                    const active = tags.includes(t);
                    return (
                      <button
                        key={t}
                        type="button"
                        className="chip"
                        aria-pressed={active}
                        title={tagTitle(t, active)}
                        onClick={() => toggleTag(t)}
                      >
                        {t}
                      </button>
                    );
                  })}
                </div>
              </div>
              <TextRow id="rv-note" label="备注" value={note} placeholder="可选, 补充说明" onChange={setNote} />
            </div>
          </div>
        </Section>
      </div>

      <footer className="panel__foot">
        {blocked && (
          <p className="reason" id="rv-reason">
            <Icon name="info" className="ico--sm" />
            <span>请先选择任务完成情况</span>
          </p>
        )}
        {err ? (
          <Button
            variant="primary"
            size="xl"
            busy={pending === "redo"}
            disabled={Boolean(pending)}
            lead={<Icon name="refresh" className="ico--lead" />}
            onClick={() => submit("redo")}
          >
            {review.trial_batch ? "标记需重采, 结束体验" : "标记需重采"}
          </Button>
        ) : (
          <Button
            variant="primary"
            size="xl"
            busy={pending === "accept"}
            disabled={!canConfirm || Boolean(pending)}
            aria-describedby={blocked ? "rv-reason" : undefined}
            lead={<Icon name="next" className="ico--lead" />}
            onClick={() => submit("accept")}
          >
            {review.trial_batch ? "确认, 结束体验" : "确认, 准备下一段"}
          </Button>
        )}
      </footer>
    </section>
  );
}
