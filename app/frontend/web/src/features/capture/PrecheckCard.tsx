import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { PrecheckView } from "../../shared/api/generated/ws-stream";
import { Icon } from "../../shared/components/Icon";
import { handleRadioGroupKeyDown } from "../../shared/components/RadioKeyNav";

const HANDS = [
  { id: "left" as const, name: "左手" },
  { id: "right" as const, name: "右手" },
  { id: "both" as const, name: "双手" },
];

interface FormDraft {
  taskId: string;
  target: string;
  wearer: string;
  instruction: string;
  scene: string;
  hands: "left" | "right" | "both";
  maxSec: string;
  note: string;
}

export function PrecheckCard({
  precheck,
  onStartBatch,
}: {
  precheck: PrecheckView;
  onStartBatch: (payload: {
    target: string;
    wearer: string;
    meta: { instruction: string; scene: string; hands: "left" | "right" | "both"; maxSec: string; note: string };
  }) => void;
}): React.ReactElement {
  const navigate = useNavigate();
  const targetRef = useRef<HTMLInputElement | null>(null);
  const maxSecRef = useRef<HTMLInputElement | null>(null);

  const [draft, setDraft] = useState<FormDraft>(() => ({
    taskId: precheck.task_id,
    target: precheck.target != null ? String(precheck.target) : "",
    wearer: precheck.wearer,
    instruction: precheck.meta?.instruction || "",
    scene: precheck.meta?.scene || "",
    hands: precheck.meta?.hands || "both",
    maxSec: precheck.meta?.max_sec != null ? String(precheck.meta.max_sec) : "",
    note: precheck.meta?.note || "",
  }));
  const [errors, setErrors] = useState<{ target?: string; maxSec?: string }>({});

  useEffect(() => {
    setDraft((prev) => {
      if (prev.taskId === precheck.task_id) return prev;
      return {
        ...prev,
        taskId: precheck.task_id,
        target: precheck.target != null ? String(precheck.target) : "",
      };
    });
    setErrors({});
  }, [precheck.task_id, precheck.target]);

  const applying = Boolean(precheck.applying);
  const d = precheck.disk;
  const o = precheck.old;
  const rewear = Boolean(draft.wearer && draft.wearer !== precheck.wearer);

  const handleSubmit = () => {
    const nextErr: { target?: string; maxSec?: string } = {};
    const validNonNegInt = (v: string) => v.trim() === "" || /^\d+$/.test(v.trim());
    if (!validNonNegInt(draft.target)) nextErr.target = "计划段数需为不小于 0 的整数, 留空为不限";
    if (!validNonNegInt(draft.maxSec)) nextErr.maxSec = "单段上限需为不小于 0 的整数秒, 留空为不限";
    if (nextErr.target || nextErr.maxSec) {
      setErrors(nextErr);
      if (nextErr.target) targetRef.current?.focus();
      else maxSecRef.current?.focus();
      return;
    }
    onStartBatch({
      target: draft.target,
      wearer: draft.wearer,
      meta: {
        instruction: draft.instruction,
        scene: draft.scene,
        hands: draft.hands,
        maxSec: draft.maxSec,
        note: draft.note,
      },
    });
  };

  return (
    <section className="card panel panel--precheck" aria-labelledby="pc-title" tabIndex={-1}>
      <header className="panel-hero">
        <div className="panel-hero__row">
          <h3 className="card__title" id="pc-title">
            批次前检查
          </h3>
          <span className="tag">草稿</span>
        </div>
      </header>

      <div className="panel__body">
        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="hardDrive" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">存储空间</h4>
            </div>
            {d.low && <span className="tag tag--warn">空间偏低</span>}
          </header>
          <div className="sec__body">
            <div className={`res-group${d.low ? " is-warn" : ""}`}>
              <div className={`res${d.low ? " is-warn" : ""}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="cpu" />
                </span>
                <span className="res__txt">
                  <span className="res__k">板端剩余</span>
                  <span className="res__v tnum">{d.board_gb != null ? <><b>{d.board_gb}</b> GB</> : "—"}</span>
                </span>
              </div>
              <div className="res">
                <span className="res__ico" aria-hidden="true">
                  <Icon name="laptop" />
                </span>
                <span className="res__txt">
                  <span className="res__k">本机剩余</span>
                  <span className="res__v tnum">
                    <b>{d.local_gb}</b> GB
                  </span>
                </span>
              </div>
              <div className={`res${d.low ? " is-warn" : ""}`}>
                <span className="res__ico" aria-hidden="true">
                  <Icon name="film" />
                </span>
                <span className="res__txt">
                  <span className="res__k">约可再录</span>
                  <span className="res__v tnum">{d.segs != null ? <><b>{d.segs}</b> 段</> : "—"}</span>
                </span>
              </div>
            </div>
            {d.low && (
              <div className="sec-alert">
                <Icon name="alert" className="ico--sm" />
                <span>空间不足会导致保存不完整. 建议先回传并清理.</span>
                <button type="button" className="btn btn--link" onClick={() => navigate("/data")}>
                  去数据页清理
                </button>
              </div>
            )}
          </div>
        </section>

        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="history" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">历史数据</h4>
            </div>
          </header>
          <div className="sec__body">
            <div className="res-group">
              <div className="res">
                <span className="res__ico" aria-hidden="true">
                  <Icon name="folder" />
                </span>
                <span className="res__txt">
                  <span className="res__k">上一批次</span>
                  <span className="res__v">{o ? <span className="res__name">{o.name}</span> : <span className="muted">—</span>}</span>
                </span>
              </div>
              <div className="res">
                <span className="res__ico" aria-hidden="true">
                  <Icon name="cloudUpload" />
                </span>
                <span className="res__txt">
                  <span className="res__k">未回传</span>
                  <span className="res__v tnum">
                    <b>{o ? o.pending : 0}</b> 段
                  </span>
                </span>
              </div>
            </div>
          </div>
        </section>

        <section className="sec">
          <header className="sec__head">
            <span className="sec__ico" aria-hidden="true">
              <Icon name="clipboard" />
            </span>
            <div className="sec__hd">
              <h4 className="sec__title">任务配置</h4>
            </div>
          </header>
          <div className="sec__body">
            <div className="ios-group">
              <div className="ios-row">
                <span className="ios-row__k">任务</span>
                <span className="ios-row__v">{precheck.task}</span>
                <span className="ios-hint" title="选择任务的入口在上方任务栏; 开始本批次后不可更换">
                  累计 {precheck.task_done} / {precheck.task_target} 段 · 在任务栏改选
                </span>
              </div>
              <div className="ios-row">
                <label className="ios-row__k" htmlFor="pc-instr">
                  任务指令
                </label>
                <input
                  id="pc-instr"
                  className="ios-input"
                  value={draft.instruction}
                  placeholder="一句话描述动作, 如: 把杯子放进托盘"
                  autoComplete="off"
                  disabled={applying}
                  onChange={(ev) => setDraft({ ...draft, instruction: ev.target.value })}
                />
              </div>
              <div className={`ios-row${errors.target ? " is-invalid" : ""}`}>
                <label className="ios-row__k" htmlFor="pc-target">
                  计划段数
                </label>
                <span className="ios-num" onClick={() => targetRef.current?.focus()}>
                  <input
                    ref={targetRef}
                    id="pc-target"
                    className="ios-input ios-input--num tnum"
                    type="text"
                    inputMode="numeric"
                    value={draft.target}
                    placeholder="不限"
                    aria-invalid={Boolean(errors.target)}
                    aria-describedby={errors.target ? "pc-target-err" : undefined}
                    disabled={applying}
                    onChange={(ev) => {
                      setDraft({ ...draft, target: ev.target.value });
                      if (errors.target) setErrors({ ...errors, target: undefined });
                    }}
                  />
                  <span className="ios-num__unit">段</span>
                </span>
                <span className="ios-hint">本批次 · 任务剩余 {Math.max(0, precheck.task_target - precheck.task_done)} 段</span>
              </div>
              {errors.target && (
                <p className="ios-err" id="pc-target-err">
                  <Icon name="error" className="ico--sm" />
                  {errors.target}
                </p>
              )}
              <div className="ios-row">
                <span className="ios-row__k" id="pc-wearer-k">
                  穿戴者
                </span>
                <DropdownMenu.Root>
                  <div className="ios-pop">
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        id="pc-wearer"
                        className="ios-pop__btn"
                        aria-labelledby="pc-wearer-k pc-wearer"
                        aria-describedby={rewear ? "pc-wearer-note" : undefined}
                        disabled={applying}
                      >
                        <span className="ios-pop__v">{draft.wearer}</span>
                        <Icon name="chevronsUpDown" className="ios-pop__ico" />
                      </button>
                    </DropdownMenu.Trigger>
                  </div>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="ios-menu" align="start" sideOffset={4}>
                      {precheck.wearers.map((w) => (
                        <DropdownMenu.Item
                          key={w}
                          className="ios-menu__item"
                          onSelect={() => setDraft({ ...draft, wearer: w })}
                        >
                          <span className="ios-menu__check" aria-hidden="true">
                            {w === draft.wearer ? <Icon name="check" /> : null}
                          </span>
                          <span>{w}</span>
                        </DropdownMenu.Item>
                      ))}
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
                {rewear && (
                  <span
                    className="ios-note"
                    id="pc-wearer-note"
                    title={`开始本批次后需重新${precheck.calib_word}并核对预览`}
                  >
                    <Icon name="alert" className="ico--sm" />
                    需重新{precheck.calib_word === "标定" ? "标定" : "校准"}
                  </span>
                )}
              </div>
            </div>

            <div className="pc-extra">
              <div className="ios-group">
                <div className="ios-row">
                  <label className="ios-row__k" htmlFor="pc-scene">
                    场景
                  </label>
                  <input
                    id="pc-scene"
                    className="ios-input"
                    value={draft.scene}
                    placeholder="如 实验室 A · 桌面"
                    autoComplete="off"
                    disabled={applying}
                    onChange={(ev) => setDraft({ ...draft, scene: ev.target.value })}
                  />
                </div>
                <div className="ios-row">
                  <span className="ios-row__k" id="pc-hands-k">
                    操作手
                  </span>
                  <div className="ios-seg" role="radiogroup" aria-labelledby="pc-hands-k" onKeyDown={handleRadioGroupKeyDown}>
                    {HANDS.map((h) => (
                      <button
                        key={h.id}
                        type="button"
                        className="ios-seg__opt"
                        role="radio"
                        aria-checked={draft.hands === h.id}
                        tabIndex={draft.hands === h.id ? 0 : -1}
                        disabled={applying}
                        onClick={() => setDraft({ ...draft, hands: h.id })}
                      >
                        {h.name}
                      </button>
                    ))}
                  </div>
                </div>
                <div className={`ios-row${errors.maxSec ? " is-invalid" : ""}`}>
                  <label className="ios-row__k" htmlFor="pc-maxsec">
                    单段上限
                  </label>
                  <span className="ios-num" onClick={() => maxSecRef.current?.focus()}>
                    <input
                      ref={maxSecRef}
                      id="pc-maxsec"
                      className="ios-input ios-input--num tnum"
                      type="text"
                      inputMode="numeric"
                      value={draft.maxSec}
                      placeholder="不限"
                      aria-invalid={Boolean(errors.maxSec)}
                      aria-describedby={errors.maxSec ? "pc-maxsec-err" : undefined}
                      disabled={applying}
                      onChange={(ev) => {
                        setDraft({ ...draft, maxSec: ev.target.value });
                        if (errors.maxSec) setErrors({ ...errors, maxSec: undefined });
                      }}
                    />
                    <span className="ios-num__unit">秒</span>
                  </span>
                </div>
                {errors.maxSec && (
                  <p className="ios-err" id="pc-maxsec-err">
                    <Icon name="error" className="ico--sm" />
                    {errors.maxSec}
                  </p>
                )}
                <div className="ios-row">
                  <label className="ios-row__k" htmlFor="pc-note">
                    备注
                  </label>
                  <input
                    id="pc-note"
                    className="ios-input"
                    value={draft.note}
                    placeholder="可选, 如物体摆放, 光照"
                    autoComplete="off"
                    disabled={applying}
                    onChange={(ev) => setDraft({ ...draft, note: ev.target.value })}
                  />
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <footer className="panel__foot">
        <button
          type="button"
          className={`btn btn--primary btn--xl btn--center${applying ? " is-busy" : ""}`}
          disabled={applying}
          onClick={handleSubmit}
        >
          <span className="btn__label">
            {applying ? <span className="spin" aria-hidden="true" /> : <Icon name="play" className="ico--fill" />}
            {applying ? precheck.applying : "开始本批次"}
          </span>
        </button>
      </footer>
    </section>
  );
}
