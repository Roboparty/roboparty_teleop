import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { BatchView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";

function copyToClipboard(text: string, onDone: (ok: boolean) => void): void {
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(
      () => onDone(true),
      () => onDone(false),
    );
    return;
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    onDone(ok);
  } catch {
    onDone(false);
  }
}

export function Batchbar({
  batch,
  reviewSegId,
  onSelectTask,
  onRename,
  onOpenWizard,
  onNote,
}: {
  batch: BatchView | null;
  reviewSegId: string;
  onSelectTask: (taskId: string) => void;
  onRename: (name: string) => void;
  onOpenWizard: () => void;
  onNote: (text: string, level?: "info" | "warn") => void;
}): React.ReactElement {
  const [nameDraft, setNameDraft] = useState(batch?.name ?? "");
  const navigate = useNavigate();

  useEffect(() => {
    setNameDraft(batch?.name ?? "");
  }, [batch?.id, batch?.name]);

  if (!batch) {
    return (
      <section className="cp-batchbar cp-batchbar--empty" aria-label="批次">
        <h3 className="bb-title">任务</h3>
        <span className="bb-empty">
          <Icon name="info" className="ico--sm" />
          正在创建批次 (日期 + 场次)…
        </span>
      </section>
    );
  }

  const commitName = () => {
    const clean = nameDraft.trim();
    if (!clean) {
      setNameDraft(batch.name);
      onNote("批次名不能为空, 已还原", "warn");
      return;
    }
    if (clean !== batch.name) {
      onRename(clean);
    }
  };

  // Tasks show their human title with the recording code (tasks/design.md §7.2).
  const taskLabel = batch.trial ? batch.task : batch.task_title ? `${batch.task_title} · ${batch.task}` : batch.task;

  const timePart = (reviewSegId.match(/^\d{8}_(\d{6}_)/) || ["", ""])[1];
  const tailPart = reviewSegId ? reviewSegId.slice(-8) : "";

  return (
    <section className="cp-batchbar" aria-label="批次">
      <h3 className="bb-title">任务</h3>

      <div className="bb-item bb-item--task">
        {batch.task_editable ? (
          <DropdownMenu.Root>
            <div className="ios-pop bb-task">
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  id="bb-task"
                  className={`ios-pop__btn bb-task__btn${batch.task_id ? "" : " is-empty"}`}
                  aria-label={`任务: ${batch.trial ? `${batch.task} (体验, 不绑定任务)` : batch.task || "未选择"}. 开始本批次后不可更换`}
                  title={
                    batch.trial
                      ? `${batch.task} · 体验一段, 不绑定任务. 可改选下发任务`
                      : batch.task
                        ? `${batch.task} · 开始本批次后不可更换`
                        : "选择本批次的任务"
                  }
                >
                  <span className="ios-pop__v">{taskLabel || "选择任务"}</span>
                  <Icon name="chevronsUpDown" className="ios-pop__ico" />
                </button>
              </DropdownMenu.Trigger>
            </div>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="ios-menu bb-task__menu" align="start" sideOffset={4}>
                {batch.task_options && batch.task_options.length > 0 ? (
                  batch.task_options.map((o) => (
                    <DropdownMenu.Item
                      key={o.id}
                      className="ios-menu__item bb-task-opt"
                      onSelect={() => onSelectTask(o.id)}
                    >
                      <span className="ios-menu__check" aria-hidden="true">
                        {o.id === batch.task_id ? <Icon name="check" /> : null}
                      </span>
                      <span className="bb-task-opt__txt">
                        <b>
                          {o.title || o.name}
                          {o.source === "local" && <span className="tag bb-task-opt__tag">本地任务</span>}
                        </b>
                        <span>
                          {o.name} · 累计 {o.done} / {o.target} 段 · 剩余 {Math.max(0, o.target - o.done)} 段
                        </span>
                      </span>
                    </DropdownMenu.Item>
                  ))
                ) : (
                  <p className="bb-task-empty">暂无可选任务 (未分配或已全部采完). 可在准备清单第 1 步体验一段.</p>
                )}
                <DropdownMenu.Separator className="ios-menu__sep" />
                <DropdownMenu.Item className="ios-menu__item bb-task-opt bb-task-opt--link" onSelect={() => navigate("/tasks")}>
                  <span className="ios-menu__check" aria-hidden="true" />
                  <span className="bb-task-opt__txt">
                    <b>查看我的任务</b>
                  </span>
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        ) : batch.task ? (
          <>
            <button
              type="button"
              className="bb-v bb-task__v"
              aria-label={`任务: ${taskLabel} (只读${batch.task_id ? ", 点击查看任务要求" : ""})`}
              aria-describedby="bb-task-lock"
              title={`${taskLabel} · ${batch.task_lock || "不可更换"}${batch.task_id ? " · 点击查看任务要求" : ""}`}
              onClick={() =>
                batch.task_id
                  ? navigate(`/tasks/${encodeURIComponent(batch.task_id)}`)
                  : onNote(`任务不可更换: ${batch.task_lock || "不可更换"}`)
              }
            >
              {taskLabel}
            </button>
            <span className="bb-lock" title={batch.task_lock || "不可更换"}>
              <Icon name="lock" className="ico--sm" />
            </span>
            <span className="sr-only" id="bb-task-lock">
              {batch.task_lock || "不可更换"}
            </span>
          </>
        ) : (
          <span className="bb-v muted">{batch.task_lock || "未选择"}</span>
        )}
        {batch.trial && (
          <span className="tag tag--primary" title="不绑定任务, 只录一段">
            体验
          </span>
        )}
      </div>

      <div className="bb-item bb-item--edit">
        <label className="bb-k" htmlFor="bb-name">
          批次
        </label>
        <input
          className="bb-name"
          id="bb-name"
          value={nameDraft}
          maxLength={40}
          autoComplete="off"
          spellCheck={false}
          aria-label="批次名称 (Enter 保存, Esc 还原)"
          title={`${batch.name} · 点击修改`}
          onChange={(ev) => setNameDraft(ev.target.value)}
          onBlur={commitName}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" && !ev.nativeEvent.isComposing) {
              ev.preventDefault();
              ev.currentTarget.blur();
            } else if (ev.key === "Escape") {
              setNameDraft(batch.name);
              ev.currentTarget.blur();
            }
          }}
        />
        <span className={`tag${batch.state === "draft" ? "" : " tag--primary"}`}>
          {batch.state === "draft" ? "草稿" : "进行中"}
        </span>
      </div>

      <div className="bb-item bb-item--wearer">
        <span className="bb-k">穿戴者</span>
        <span className="bb-v">{batch.wearer}</span>
      </div>

      <div className="bb-item bb-item--device">
        <span className="bb-k">输入设备</span>
        <span className="bb-v">{batch.device}</span>
      </div>

      {reviewSegId && (
        <div className="bb-item bb-item--seg">
          <span className="bb-k">录制编号</span>
          <span className="bb-v res__code" title={reviewSegId}>
            <span className="seg-t">{timePart}</span>
            {tailPart}
          </span>
          <button
            type="button"
            className="bb-copy"
            aria-label="复制录制编号"
            title="复制录制编号"
            onClick={() =>
              copyToClipboard(reviewSegId, (ok) =>
                onNote(ok ? "已复制录制编号" : "复制录制编号失败, 请手动选择编号", ok ? "info" : "warn"),
              )
            }
          >
            <Icon name="copy" className="ico--sm" />
          </button>
        </div>
      )}

      <span className="bb-spacer" />

      <div className="bb-progress">
        {batch.trial ? (
          <>
            <span className="bb-k">进度</span>
            <span className="tnum">
              本批次 <b>{batch.done}</b> / {batch.plan || 1} 段
            </span>
          </>
        ) : batch.task_target == null ? (
          <>
            <span className="bb-k">进度</span>
            <span className="muted">选择任务后显示</span>
          </>
        ) : (
          <>
            <span className="bb-k">任务进度</span>
            <span className="tnum">
              已完成 <b>{batch.task_done ?? 0}</b> / {batch.task_target}
            </span>
            <span
              className="bb-bar"
              role="progressbar"
              aria-label="任务累计进度"
              aria-valuemin={0}
              aria-valuemax={batch.task_target}
              aria-valuenow={batch.task_done ?? 0}
            >
              <span
                style={{
                  width: `${Math.min(100, Math.round(((batch.task_done ?? 0) / batch.task_target) * 100))}%`,
                }}
              />
            </span>
            <span className="bb-this tnum">
              本批次 {batch.done}
              {batch.plan ? ` / ${batch.plan}` : ""}
            </span>
          </>
        )}
      </div>

      <div className="bb-counts">
        <span className={`tag${batch.redo ? " tag--err" : ""}`}>待重采 {batch.redo}</span>
        <span className={`tag${batch.deferred ? " tag--warn" : ""}`}>待补记 {batch.deferred}</span>
      </div>

      <Button size="sm" disabled={Boolean(batch.end_blocked)} title={batch.end_blocked || undefined} onClick={onOpenWizard}>
        {batch.trial ? "结束体验" : "结束批次"}
      </Button>
    </section>
  );
}
