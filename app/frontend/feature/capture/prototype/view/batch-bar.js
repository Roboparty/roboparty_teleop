import { attr, esc, icon, spin } from "./markup.js";

export function renderBatchbar(b, edit) {
  if (!b) return `<h3 class="bb-title">批次</h3><span class="bb-empty">${icon("info", "ico--sm")}就绪后自动创建 (日期 + 场次), 无需手动创建.</span>`;
  const editing = (f) => edit && edit.field === f;
  const editor = (f, label) => `<input class="bb-input" data-k="edit-${f}" data-input="edit" aria-label="${label}" value="${esc(edit.value)}">
    <button type="button" class="btn btn--primary btn--sm" data-act="ui" data-ui="edit-save">${f === "task" ? "应用" : "保存"}</button>
    <button type="button" class="btn btn--secondary btn--sm" data-act="ui" data-ui="edit-cancel">取消</button>`;
  const pct = b.target ? Math.min(100, Math.round((b.done / b.target) * 100)) : 0;
  const stateTag = b.state === "draft" ? `<span class="tag tag--warn">草稿</span>` : `<span class="tag tag--primary">进行中</span>`;
  const taskEditable = b.state === "open" && b.canEditTask;
  return `
    <h3 class="bb-title">批次</h3>
    <div class="bb-item"><span class="bb-k">名称</span>${editing("name") ? editor("name", "批次名") : `<span class="bb-v">${esc(b.name)}</span>${stateTag}<button type="button" class="bb-edit" data-act="ui" data-ui="edit" data-field="name" data-k="bb-name" aria-label="修改批次名" title="修改批次名">${icon("edit", "ico--sm")}</button>`}</div>
    <div class="bb-item"><span class="bb-k">任务</span>${editing("task") ? editor("task", "任务名") : `<span class="bb-v">${esc(b.task)}</span>${b.state === "open" ? `<button type="button" class="bb-edit" data-act="ui" data-ui="edit" data-field="task" data-k="bb-task" aria-label="修改任务名"${attr(!taskEditable, "disabled")} title="${taskEditable ? "修改任务名" : "仅在待录制时可改"}">${icon("edit", "ico--sm")}</button>` : ""}`}</div>
    ${b.applying ? `<div class="bb-item applying" style="margin:0">${spin}${esc(b.applying)}</div>` : ""}
    <div class="bb-item"><span class="bb-k">穿戴者</span><span class="bb-v">${esc(b.wearer)}</span></div>
    <div class="bb-item"><span class="bb-k">输入设备</span><span class="bb-v">${esc(b.device)}</span></div>
    <span class="bb-spacer"></span>
    <div class="bb-progress"><span class="bb-k">进度</span><span class="tnum">已完成 <b>${b.done}</b>${b.target ? ` / 目标 ${b.target}` : ""}</span>${b.target ? `<span class="bb-bar" role="progressbar" aria-label="批次进度" aria-valuemin="0" aria-valuemax="${b.target}" aria-valuenow="${b.done}"><span style="width:${pct}%"></span></span>` : ""}</div>
    <div class="bb-counts"><span class="tag${b.redo ? " tag--err" : ""}">待重采 ${b.redo}</span><span class="tag${b.deferred ? " tag--warn" : ""}">待补记 ${b.deferred}</span></div>
    <button type="button" class="btn btn--secondary btn--sm" data-act="cmd" data-cmd="wizard_open" data-k="bb-end">结束批次</button>`;
}
