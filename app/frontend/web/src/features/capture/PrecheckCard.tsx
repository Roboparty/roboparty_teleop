import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useEffect, useRef, useState } from "react";
import type { PrecheckView } from "../../shared/api/generated/ws-stream";
import { handleRadioGroupKeyDown } from "../../shared/a11y/radioGroup";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import { NumberRow, TextRow } from "./formRows";
import { Metric, Section } from "./ui";

type Hands = "left" | "right" | "both";

const HANDS: Array<{ id: Hands; name: string }> = [
  { id: "left", name: "左手" },
  { id: "right", name: "右手" },
  { id: "both", name: "双手" },
];

interface FormDraft {
  taskId: string;
  target: string;
  wearer: string;
  instruction: string;
  scene: string;
  hands: Hands;
  maxSec: string;
  note: string;
}

type NumberField = "target" | "maxSec";

export type BatchStartPayload = {
  target: string;
  wearer: string;
  meta: { instruction: string; scene: string; hands: Hands; maxSec: string; note: string };
};

const optionalNumber = (v: number | null | undefined) => (v != null ? String(v) : "");
const isBlankOrNonNegInt = (v: string) => /^\d*$/.test(v.trim());

function initialDraft(p: PrecheckView): FormDraft {
  return {
    taskId: p.task_id,
    target: optionalNumber(p.target),
    wearer: p.wearer,
    instruction: p.meta?.instruction || "",
    scene: p.meta?.scene || "",
    hands: p.meta?.hands || "both",
    maxSec: optionalNumber(p.meta?.max_sec),
    note: p.meta?.note || "",
  };
}

function WearerSelect({
  value,
  wearers,
  disabled,
  describedBy,
  onChange,
}: {
  value: string;
  wearers: string[];
  disabled: boolean;
  describedBy?: string;
  onChange: (wearer: string) => void;
}): React.ReactElement {
  return (
    <DropdownMenu.Root>
      <div className="ios-pop">
        <DropdownMenu.Trigger asChild>
          <button
            type="button"
            id="pc-wearer"
            className="ios-pop__btn"
            aria-labelledby="pc-wearer-k pc-wearer"
            aria-describedby={describedBy}
            disabled={disabled}
          >
            <span className="ios-pop__v">{value}</span>
            <Icon name="chevronsUpDown" className="ios-pop__ico" />
          </button>
        </DropdownMenu.Trigger>
      </div>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="ios-menu" align="start" sideOffset={4}>
          {wearers.map((w) => (
            <DropdownMenu.Item key={w} className="ios-menu__item" onSelect={() => onChange(w)}>
              <span className="ios-menu__check" aria-hidden="true">
                {w === value ? <Icon name="check" /> : null}
              </span>
              <span>{w}</span>
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function PrecheckCard({
  precheck,
  onStartBatch,
}: {
  precheck: PrecheckView;
  onStartBatch: (payload: BatchStartPayload) => void;
}): React.ReactElement {
  const inputRefs = {
    target: useRef<HTMLInputElement | null>(null),
    maxSec: useRef<HTMLInputElement | null>(null),
  };
  const [draft, setDraft] = useState(() => initialDraft(precheck));
  const [errors, setErrors] = useState<Partial<Record<NumberField, string>>>({});

  // A different task brings its own planned segment count; the rest of the draft is kept.
  useEffect(() => {
    setDraft((prev) =>
      prev.taskId === precheck.task_id ? prev : { ...prev, taskId: precheck.task_id, target: optionalNumber(precheck.target) },
    );
    setErrors({});
  }, [precheck.task_id, precheck.target]);

  const setField = <K extends keyof FormDraft>(key: K, value: FormDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const setNumber = (key: NumberField) => (value: string) => {
    setField(key, value);
    setErrors((e) => ({ ...e, [key]: undefined }));
  };

  const applying = Boolean(precheck.applying);
  const { disk, old } = precheck;
  const rewear = Boolean(draft.wearer && draft.wearer !== precheck.wearer);

  const submit = () => {
    const next: Partial<Record<NumberField, string>> = {};
    if (!isBlankOrNonNegInt(draft.target)) next.target = "计划段数需为不小于 0 的整数, 留空为不限";
    if (!isBlankOrNonNegInt(draft.maxSec)) next.maxSec = "单段上限需为不小于 0 的整数秒, 留空为不限";
    const firstInvalid = (["target", "maxSec"] as const).find((k) => next[k]);
    if (firstInvalid) {
      setErrors(next);
      inputRefs[firstInvalid].current?.focus();
      return;
    }
    const { target, wearer, instruction, scene, hands, maxSec, note } = draft;
    onStartBatch({ target, wearer, meta: { instruction, scene, hands, maxSec, note } });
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
        <Section icon="hardDrive" title="存储空间" aside={disk.low && <span className="tag tag--warn">空间偏低</span>}>
          <div className={`res-group${disk.low ? " is-warn" : ""}`}>
            <Metric icon="cpu" label="板端剩余" tone={disk.low ? "warn" : undefined} tnum>
              {disk.board_gb != null ? (
                <>
                  <b>{disk.board_gb}</b> GB
                </>
              ) : (
                "—"
              )}
            </Metric>
            <Metric icon="laptop" label="本机剩余" tnum>
              <b>{disk.local_gb}</b> GB
            </Metric>
            <Metric icon="film" label="约可再录" tone={disk.low ? "warn" : undefined} tnum>
              {disk.segs != null ? (
                <>
                  <b>{disk.segs}</b> 段
                </>
              ) : (
                "—"
              )}
            </Metric>
          </div>
        </Section>

        <Section icon="history" title="历史数据">
          <div className="res-group">
            <Metric icon="folder" label="上一批次">
              {old ? <span className="res__name">{old.name}</span> : <span className="muted">—</span>}
            </Metric>
            <Metric icon="cloudUpload" label="未回传" tnum>
              <b>{old ? old.pending : 0}</b> 段
            </Metric>
          </div>
        </Section>

        <Section icon="clipboard" title="任务配置">
          <div className="ios-group">
            <div className="ios-row">
              <span className="ios-row__k">任务</span>
              <span className="ios-row__v">{precheck.task}</span>
              <span className="ios-hint" title="选择任务的入口在上方任务栏; 开始本批次后不可更换">
                累计 {precheck.task_done} / {precheck.task_target} 段 · 在任务栏改选
              </span>
            </div>
            <TextRow
              id="pc-instr"
              label="任务指令"
              value={draft.instruction}
              placeholder="一句话描述动作, 如: 把杯子放进托盘"
              disabled={applying}
              onChange={(v) => setField("instruction", v)}
            />
            <NumberRow
              id="pc-target"
              label="计划段数"
              unit="段"
              value={draft.target}
              error={errors.target}
              inputRef={inputRefs.target}
              disabled={applying}
              hint={
                <span className="ios-hint">
                  本批次 · 任务剩余 {Math.max(0, precheck.task_target - precheck.task_done)} 段
                </span>
              }
              onChange={setNumber("target")}
            />
            <div className="ios-row">
              <span className="ios-row__k" id="pc-wearer-k">
                穿戴者
              </span>
              <WearerSelect
                value={draft.wearer}
                wearers={precheck.wearers}
                disabled={applying}
                describedBy={rewear ? "pc-wearer-note" : undefined}
                onChange={(w) => setField("wearer", w)}
              />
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
              <TextRow
                id="pc-scene"
                label="场景"
                value={draft.scene}
                placeholder="如 实验室 A · 桌面"
                disabled={applying}
                onChange={(v) => setField("scene", v)}
              />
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
                      onClick={() => setField("hands", h.id)}
                    >
                      {h.name}
                    </button>
                  ))}
                </div>
              </div>
              <NumberRow
                id="pc-maxsec"
                label="单段上限"
                unit="秒"
                value={draft.maxSec}
                error={errors.maxSec}
                inputRef={inputRefs.maxSec}
                disabled={applying}
                onChange={setNumber("maxSec")}
              />
              <TextRow
                id="pc-note"
                label="备注"
                value={draft.note}
                placeholder="可选, 如物体摆放, 光照"
                disabled={applying}
                onChange={(v) => setField("note", v)}
              />
            </div>
          </div>
        </Section>
      </div>

      <footer className="panel__foot">
        <Button
          variant="primary"
          size="xl"
          busy={applying}
          lead={<Icon name="play" className="ico--fill" />}
          onClick={submit}
        >
          {applying ? precheck.applying : "开始本批次"}
        </Button>
      </footer>
    </section>
  );
}
