import { attr, esc, icon, spin } from "./markup.js";

// 批次名与任务名: 与"任务配置"的 iOS 行一致 — 直接可编辑, 无需点按钮进入编辑态, 两者同一种输入框.
// 静止时看起来是普通文字, 悬停浮现浅底提示可编辑, 聚焦时描边; Enter / 失焦保存, Esc 还原.
// 任务名仅在待录制时可改, 其余时候只读 (同样式, 不响应悬停); 改动后重启遥操 (约 3 秒).
export function renderBatchbar(b, nameDraft, taskDraft) {
  if (!b) return `<h3 class="bb-title">批次</h3><span class="bb-empty">${icon("info", "ico--sm")}就绪后自动创建 (日期 + 场次), 无需手动创建.</span>`;
  const pct = b.target ? Math.min(100, Math.round((b.done / b.target) * 100)) : 0;
  const stateTag = b.state === "draft" ? `<span class="tag">草稿</span>` : `<span class="tag tag--primary">进行中</span>`;
  const taskEditable = b.state === "open" && b.canEditTask;
  // 只读时: 输入框后显示锁图标 (可见的不可编辑提示), 原因写在图标的提示与读屏描述中.
  const lock = taskEditable ? "" : `<span class="bb-lock" title="${esc(b.taskLock)}">${icon("lock", "ico--sm")}<span class="sr-only" id="bb-task-lock">${esc(b.taskLock)}</span></span>`;
  return `
    <h3 class="bb-title">批次</h3>
    <div class="bb-item"><label class="bb-k" for="bb-name">名称</label><input class="bb-name" id="bb-name" data-k="bb-name" data-input="bb-name" value="${esc(nameDraft ?? b.name)}" maxlength="40" autocomplete="off" spellcheck="false" aria-label="批次名称 (Enter 保存, Esc 还原)" title="${esc(b.name)} · 点击修改">${stateTag}</div>
    <div class="bb-item"><label class="bb-k" for="bb-task">任务</label><input class="bb-name" id="bb-task" data-k="bb-task" data-input="bb-task" value="${esc(taskEditable ? taskDraft ?? b.task : b.task)}" maxlength="40" autocomplete="off" spellcheck="false" aria-label="${taskEditable ? "任务名 (Enter 保存, Esc 还原; 改动后重启遥操约 3 秒)" : "任务名, 只读"}"${attr(!taskEditable, "aria-describedby", "bb-task-lock")} title="${esc(b.task)} · ${taskEditable ? "点击修改, 改动后重启遥操约 3 秒" : esc(b.taskLock)}"${attr(!taskEditable, "readonly")}>${lock}</div>
    ${b.applying ? `<div class="bb-item applying" style="margin:0">${spin}${esc(b.applying)}</div>` : ""}
    <div class="bb-item"><span class="bb-k">穿戴者</span><span class="bb-v">${esc(b.wearer)}</span></div>
    <div class="bb-item"><span class="bb-k">输入设备</span><span class="bb-v">${esc(b.device)}</span></div>
    <span class="bb-spacer"></span>
    <div class="bb-progress"><span class="bb-k">进度</span><span class="tnum">已完成 <b>${b.done}</b>${b.target ? ` / 目标 ${b.target}` : ""}</span>${b.target ? `<span class="bb-bar" role="progressbar" aria-label="批次进度" aria-valuemin="0" aria-valuemax="${b.target}" aria-valuenow="${b.done}"><span style="width:${pct}%"></span></span>` : ""}</div>
    <div class="bb-counts"><span class="tag${b.redo ? " tag--err" : ""}">待重采 ${b.redo}</span><span class="tag${b.deferred ? " tag--warn" : ""}">待补记 ${b.deferred}</span></div>
    <button type="button" class="btn btn--secondary btn--sm" data-act="cmd" data-cmd="wizard_open" data-k="bb-end">结束批次</button>`;
}
