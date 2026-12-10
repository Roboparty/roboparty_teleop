import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { ReviewView } from "../../shared/api/generated/ws-stream";
import { Icon } from "../../shared/components/Icon";
import { handleRadioGroupKeyDown } from "../../shared/components/RadioKeyNav";

const COMPLETIONS = ["成功", "失败", "中断"] as const;

export function ReviewCard({
  review,
  markTags,
  restoreNote,
  onCommand,
}: {
  review: ReviewView;
  markTags: string[];
  restoreNote: string;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
}): React.ReactElement {
  const navigate = useNavigate();
  const [completion, setCompletion] = useState<string | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [note, setNote] = useState("");

  useEffect(() => {
    setCompletion(null);
    setTags(Array.from(new Set((review.marks || []).map((m) => m.tag))));
    setNote("");
  }, [review.session_id]);

  const err = review.error;
  const pending = review.pending;
  const canConfirm = Boolean(completion);
  const blocked = !err && !canConfirm;
  const missing = (review.missing_topics || []).length;
  const keptMarks = (review.marks || []).filter((m) => tags.includes(m.tag));
  const markTagSet = new Set((review.marks || []).map((m) => m.tag));

  const submit = (cmd: "accept" | "defer" | "redo") => {
    onCommand(cmd, {
      completion,
      tags,
      marks: keptMarks,
      note: note.trim(),
    });
  };

  const toggleTag = (t: string) => {
    setTags((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]));
  };

  const nextText = review.trial_batch ? "结束体验" : "准备下一段";
  const deferSub = review.trial_batch ? "先结束体验, 之后在数据页补填验收信息" : "先进入下一段, 之后在数据页补填验收信息";
  const sidePending = Boolean(pending && !(err ? pending === "redo" : pending === "accept"));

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
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className="head-btn"
                aria-label="更多处理方式"
                title={sidePending ? "处理中" : "更多处理方式"}
                disabled={Boolean(pending)}
              >
                {sidePending ? <span className="spin" aria-hidden="true" /> : <Icon name="more" />}
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu__pop" align="end" sideOffset={6} style={{ position: "static" }}>
                {err ? (
                  <>
                    <DropdownMenu.Item
                      className="menu__item"
                      disabled={!canConfirm}
                      onSelect={() => canConfirm && submit("accept")}
                    >
                      <b>仍然确认</b>
                      <span>{canConfirm ? `判断本段可用时, 按正常段确认并${nextText}` : "先选择任务完成情况后可确认"}</span>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item className="menu__item" onSelect={() => submit("defer")}>
                      <b>稍后补记</b>
                      <span>{deferSub}</span>
                    </DropdownMenu.Item>
                  </>
                ) : (
                  <>
                    <DropdownMenu.Item className="menu__item" onSelect={() => submit("defer")}>
                      <b>稍后补记</b>
                      <span>{deferSub}</span>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item className="menu__item" onSelect={() => submit("redo")}>
                      <b>标记需重采</b>
                      <span>
                        {review.trial_batch ? "本段不计入有效数据, 结束体验" : "本段不计入有效数据, 批次条待重采 +1"}
                      </span>
                    </DropdownMenu.Item>
                  </>
                )}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      </header>

      <div className="panel__body">
        {/* Formal capture/design.md §5.4 requirement: restore prompt banner if robot is still following */}
        {(review.robot_following || review.robot_restoring) && (
          <div className="rv-restore" role="status">
            <div className="rv-restore__row">
              <Icon name="alert" className="ico--sm" />
              <span>{review.robot_restoring ? "机器人正在复原中…" : "机器人仍在跟随, 建议先复原"}</span>
              <button
                type="button"
                className={`btn btn--secondary btn--sm${review.robot_restoring ? " is-busy" : ""}`}
                disabled={Boolean(review.robot_restoring)}
                onClick={() => onCommand("restore")}
              >
                {review.robot_restoring ? (
                  <>
                    <span className="spin" aria-hidden="true" />
                    复原中…
                  </>
                ) : (
                  "复原"
                )}
              </button>
            </div>
            <p className="help">{restoreNote}</p>
          </div>
        )}

        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="shield" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">自动核对</h4>
            </div>
            {err ? (
              <span className="tag tag--err">有异常</span>
            ) : (
              <span className="tag tag--ok">
                <Icon name="check" className="ico--sm" />
                通过
              </span>
            )}
          </header>
          <div className="sec__body">
            <div className="res-group rv-metrics">
              <div className="res">
                <span className="res__ico" aria-hidden="true">
                  <Icon name="timer" />
                </span>
                <span className="res__txt">
                  <span className="res__k">时长</span>
                  <span className="res__v tnum">
                    <b>{review.duration_text}</b>
                  </span>
                </span>
              </div>
              <div className={`res ${review.result === "saved" ? "is-ok" : "is-err"}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="save" />
                </span>
                <span className="res__txt">
                  <span className="res__k">结果</span>
                  <span className="res__v">{review.result === "saved" ? "已保存" : "不完整"}</span>
                </span>
              </div>
              <div className={`res ${review.counts_final ? "is-ok" : "is-err"}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="database" />
                </span>
                <span className="res__txt">
                  <span className="res__k">完整性</span>
                  <span className="res__v">{review.counts_final ? "正常" : "未完成"}</span>
                </span>
              </div>
              <div className={`res ${missing === 0 ? "is-ok" : "is-err"}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="radio" />
                </span>
                <span className="res__txt">
                  <span className="res__k">缺失话题</span>
                  <span className="res__v">{missing ? `${missing} 个` : "无"}</span>
                </span>
              </div>
            </div>
            {review.trial && (
              <div className="rv-trial-tip">
                <Icon name="info" className="ico--sm" />
                <span>首段试采: 建议先回传并回放首段, 再继续正式采集.</span>
                <button type="button" className="btn btn--link" onClick={() => navigate("/data")}>
                  去质检
                </button>
              </div>
            )}
          </div>
        </section>

        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="clipboard" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">人工补充</h4>
            </div>
          </header>
          <div className="sec__body">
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
                    {COMPLETIONS.map((c, idx) => (
                      <button
                        key={c}
                        type="button"
                        className="ios-seg__opt"
                        role="radio"
                        aria-checked={completion === c}
                        tabIndex={canConfirm ? (completion === c ? 0 : -1) : idx === 0 ? 0 : -1}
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
                      const fromMark = markTagSet.has(t);
                      const atList = (review.marks || [])
                        .filter((m) => m.tag === t)
                        .map((m) => m.at)
                        .join(", ");
                      return (
                        <button
                          key={t}
                          type="button"
                          className="chip"
                          aria-pressed={active}
                          title={
                            fromMark
                              ? active
                                ? `来自录制内标记 (${atList}), 取消后该标记不计入`
                                : `录制内标记 (${atList}) 已移除, 选中可恢复`
                              : undefined
                          }
                          onClick={() => toggleTag(t)}
                        >
                          {t}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <div className="ios-row">
                  <label className="ios-row__k" htmlFor="rv-note">
                    备注
                  </label>
                  <input
                    id="rv-note"
                    className="ios-input"
                    value={note}
                    placeholder="可选, 补充说明"
                    autoComplete="off"
                    onChange={(ev) => setNote(ev.target.value)}
                  />
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <footer className="panel__foot">
        {blocked && (
          <p className="reason" id="rv-reason">
            <Icon name="info" className="ico--sm" />
            <span>请先选择任务完成情况</span>
          </p>
        )}
        {err ? (
          <button
            type="button"
            className={`btn btn--primary btn--xl btn--center${pending === "redo" ? " is-busy" : ""}`}
            disabled={Boolean(pending)}
            onClick={() => submit("redo")}
          >
            <span className="btn__label">
              {pending === "redo" ? <span className="spin" aria-hidden="true" /> : <Icon name="refresh" className="ico--lead" />}
              {review.trial_batch ? "标记需重采, 结束体验" : "标记需重采"}
            </span>
          </button>
        ) : (
          <button
            type="button"
            className={`btn btn--primary btn--xl btn--center${pending === "accept" ? " is-busy" : ""}`}
            disabled={!canConfirm || Boolean(pending)}
            aria-describedby={blocked ? "rv-reason" : undefined}
            onClick={() => submit("accept")}
          >
            <span className="btn__label">
              {pending === "accept" ? <span className="spin" aria-hidden="true" /> : <Icon name="next" className="ico--lead" />}
              {review.trial_batch ? "确认, 结束体验" : "确认, 准备下一段"}
            </span>
          </button>
        )}
      </footer>
    </section>
  );
}
