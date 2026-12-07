import { esc, icon } from "./markup.js";

// 批次名与任务名: 与"任务配置"的 iOS 行一致 — 直接可编辑, 无需点按钮进入编辑态, 两者同一种输入框.
// 静止时看起来是普通文字, 悬停浮现浅底提示可编辑, 聚焦时描边; Enter / 失焦保存, Esc 还原. 输入框宽度随内容 (见 .bb-name).
// 任务名仅在待录制时可改 (改动后重启遥操, 约 3 秒); 不可改时为只读输入框, 后跟锁图标. 原因: 悬停提示 (输入框与锁图标),
// 读屏经 aria-describedby, 键盘 / 触屏在点击或试图输入时把原因写入"最近操作" (controller/events.js).
// 应用任务名期间同样只读, 原因为"正在应用任务名".
// 本段录制编号: 段验收期间单段采集流程的录制分区不在页面上, 编号作为只读上下文放在批次条, 可复制.
// 批次名已含日期, 条内只显示编号的 时间_随机串 部分 (区分各段靠这部分); 很窄时只留随机串, 悬停提示与复制都给完整编号.
export function renderBatchbar(b, nameDraft, taskDraft, segId = "") {
  if (!b) return `<h3 class="bb-title">批次</h3><span class="bb-empty">${icon("info", "ico--sm")}就绪后自动创建 (日期 + 场次), 无需手动创建.</span>`;
  const pct = b.target ? Math.min(100, Math.round((b.done / b.target) * 100)) : 0;
  const stateTag = b.state === "draft" ? `<span class="tag">草稿</span>` : `<span class="tag tag--primary">进行中</span>`;
  const taskEditable = b.state === "open" && b.canEditTask;
  const lock = b.taskLock || "仅在待录制时可改";
  const task = taskEditable
    ? `<label class="bb-k" for="bb-task">任务</label><input class="bb-name" id="bb-task" data-k="bb-task" data-input="bb-task" value="${esc(taskDraft ?? b.task)}" maxlength="40" autocomplete="off" spellcheck="false" aria-label="任务名 (Enter 保存, Esc 还原; 改动后重启遥操约 3 秒)" title="${esc(b.task)} · 点击修改, 改动后重启遥操约 3 秒">`
    : `<label class="bb-k" for="bb-task">任务</label><input class="bb-name" id="bb-task" data-k="bb-task" data-input="bb-task" value="${esc(b.task)}" readonly aria-label="任务名 (只读)" aria-describedby="bb-task-lock" data-lock="${esc(lock)}" title="${esc(b.task)} · ${esc(lock)}">`
      + `<span class="bb-lock" title="${esc(lock)}">${icon("lock", "ico--sm")}</span><span class="sr-only" id="bb-task-lock">${esc(lock)}</span>`;
  return `
    <h3 class="bb-title">批次</h3>
    <div class="bb-item bb-item--edit"><label class="bb-k" for="bb-name">名称</label><input class="bb-name" id="bb-name" data-k="bb-name" data-input="bb-name" value="${esc(nameDraft ?? b.name)}" maxlength="40" autocomplete="off" spellcheck="false" aria-label="批次名称 (Enter 保存, Esc 还原)" title="${esc(b.name)} · 点击修改">${stateTag}</div>
    <div class="bb-item bb-item--edit">${task}</div>
    <div class="bb-item bb-item--wearer"><span class="bb-k">穿戴者</span><span class="bb-v">${esc(b.wearer)}</span></div>
    <div class="bb-item bb-item--device"><span class="bb-k">输入设备</span><span class="bb-v">${esc(b.device)}</span></div>
    ${segId ? `<div class="bb-item bb-item--seg"><span class="bb-k">录制编号</span><span class="bb-v res__code" title="${esc(segId)}"><span class="seg-t">${esc((segId.match(/^\d{8}_(\d{6}_)/) || ["", ""])[1])}</span>${esc(segId.slice(-8))}</span><button type="button" class="bb-copy" data-act="copy" data-text="${esc(segId)}" data-k="bb-copy" aria-label="复制录制编号" title="复制录制编号">${icon("copy", "ico--sm")}</button></div>` : ""}
    <span class="bb-spacer"></span>
    <div class="bb-progress"><span class="bb-k">进度</span><span class="tnum">已完成 <b>${b.done}</b>${b.target ? ` / 目标 ${b.target}` : ""}</span>${b.target ? `<span class="bb-bar" role="progressbar" aria-label="批次进度" aria-valuemin="0" aria-valuemax="${b.target}" aria-valuenow="${b.done}"><span style="width:${pct}%"></span></span>` : ""}</div>
    <div class="bb-counts"><span class="tag${b.redo ? " tag--err" : ""}">待重采 ${b.redo}</span><span class="tag${b.deferred ? " tag--warn" : ""}">待补记 ${b.deferred}</span></div>
    <button type="button" class="btn btn--secondary btn--sm" data-act="cmd" data-cmd="wizard_open" data-k="bb-end">结束批次</button>`;
}
