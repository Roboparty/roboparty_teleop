import { attr, esc, icon } from "./markup.js";

// 批次条 (标题"任务": 一批任务). 依次为: 任务下拉 | 批次名 | 穿戴者 | 输入设备 | (段验收时) 录制编号 | 进度 | 计数 | 结束批次.
// 任务: 一个批次绑定一个下发任务. 选择任务的控件只有这里的下拉 (iOS 弹出按钮), 只列没采完的任务;
// 草稿期间可改选, 不弹确认; 开始本批次 (或开始体验) 后锁定为只读文字 + 锁图标. 原因: 悬停提示, 读屏经 aria-describedby,
// 键盘 / 触屏点击时把原因写入"最近操作" (controller/events.js, data-act="note").
// 体验批次 (不绑定任务) 显示自动生成的任务名与"体验"标签; 草稿期间下拉仍可用, 选中下发任务即取消体验.
// 批次名: 一次现场作业的标识 (日期 + 场次), 直接可编辑: 静止时看起来是普通文字, 悬停浮现浅底, 聚焦时描边; Enter / 失焦保存, Esc 还原.
// 进度: 任务的累计进度 (此前各批次 + 本批次), 旁边写本批次的段数; 体验批次只写本批次 x / 1.
// 本段录制编号: 段验收期间单段采集流程的录制分区不在页面上, 编号作为只读上下文放在批次条, 可复制.
// 批次名已含日期, 条内只显示编号的 时间_随机串 部分 (区分各段靠这部分); 很窄时只留随机串, 悬停提示与复制都给完整编号.
function taskField(b, menu) {
  const trialTag = b.trial ? `<span class="tag tag--primary" title="不绑定任务, 只录一段">体验</span>` : "";
  if (b.taskEditable) {
    const open = menu === "bb-task";
    const opts = b.taskOptions;
    const items = opts.length
      ? opts.map((o) => `<button type="button" class="ios-menu__item bb-task-opt" role="menuitemradio" aria-checked="${o.id === b.taskId}" tabindex="-1" data-act="pick" data-field="bb-task" data-value="${esc(o.id)}" data-k="bb-task-opt-${esc(o.id)}">
          <span class="ios-menu__check" aria-hidden="true">${o.id === b.taskId ? icon("check") : ""}</span>
          <span class="bb-task-opt__txt"><b>${esc(o.name)}</b><span>累计 ${o.done} / ${o.target} 段 · 剩余 ${o.target - o.done} 段</span></span></button>`).join("")
      : `<p class="bb-task-empty">暂无可选任务 (未下发或已全部采完). 可在准备清单第 1 步体验一段.</p>`;
    return `<div class="menu ios-pop bb-task">
      <button type="button" class="ios-pop__btn bb-task__btn${b.taskId ? "" : " is-empty"}" id="bb-task" aria-haspopup="menu" aria-expanded="${open}" aria-label="任务: ${esc(b.trial ? `${b.task} (体验, 不绑定任务)` : b.task || "未选择")}. 开始本批次后不可更换" title="${esc(b.trial ? `${b.task} · 体验一段, 不绑定任务. 可改选下发任务` : b.task ? `${b.task} · 开始本批次后不可更换` : "选择本批次的任务")}" data-act="ui" data-ui="menu" data-menu="bb-task" data-k="bb-task">
        <span class="ios-pop__v">${esc(b.task || "选择任务")}</span>${icon("chevronsUpDown", "ios-pop__ico")}</button>
      ${open ? `<div class="menu__pop ios-menu bb-task__menu" role="menu" aria-label="选择任务">${items}</div>` : ""}</div>${trialTag}`;
  }
  if (!b.task) {
    // 草稿且正在开始 (极短) 等: 只读占位.
    return `<span class="bb-v muted">${esc(b.taskLock || "未选择")}</span>`;
  }
  const lock = b.taskLock || "不可更换";
  // 只读: 按钮外观同普通文字, 点击 / Enter 把不可更换的原因写入"最近操作".
  return `<button type="button" class="bb-v bb-task__v" data-act="note" data-text="${esc(`任务不可更换: ${lock}`)}" data-k="bb-task" aria-label="任务: ${esc(b.task)} (只读)" aria-describedby="bb-task-lock" title="${esc(b.task)} · ${esc(lock)}">${esc(b.task)}</button>`
    + `<span class="bb-lock" title="${esc(lock)}">${icon("lock", "ico--sm")}</span><span class="sr-only" id="bb-task-lock">${esc(lock)}</span>${trialTag}`;
}

function progress(b) {
  if (b.trial) return `<div class="bb-progress"><span class="bb-k">进度</span><span class="tnum">本批次 <b>${b.done}</b> / ${b.plan || 1} 段</span></div>`;
  if (b.taskTarget == null) return `<div class="bb-progress"><span class="bb-k">进度</span><span class="muted">选择任务后显示</span></div>`;
  const pct = Math.min(100, Math.round((b.taskDone / b.taskTarget) * 100));
  return `<div class="bb-progress"><span class="bb-k">任务进度</span><span class="tnum">已完成 <b>${b.taskDone}</b> / ${b.taskTarget}</span>`
    + `<span class="bb-bar" role="progressbar" aria-label="任务累计进度" aria-valuemin="0" aria-valuemax="${b.taskTarget}" aria-valuenow="${b.taskDone}"><span style="width:${pct}%"></span></span>`
    + `<span class="bb-this tnum">本批次 ${b.done}${b.plan ? ` / ${b.plan}` : ""}</span></div>`;
}

export function renderBatchbar(b, nameDraft, segId = "", menu = null) {
  if (!b) return `<h3 class="bb-title">任务</h3><span class="bb-empty">${icon("info", "ico--sm")}正在创建批次 (日期 + 场次)…</span>`;
  const stateTag = b.state === "draft" ? `<span class="tag">草稿</span>` : `<span class="tag tag--primary">进行中</span>`;
  return `
    <h3 class="bb-title">任务</h3>
    <div class="bb-item bb-item--task">${taskField(b, menu)}</div>
    <div class="bb-item bb-item--edit"><label class="bb-k" for="bb-name">批次</label><input class="bb-name" id="bb-name" data-k="bb-name" data-input="bb-name" value="${esc(nameDraft ?? b.name)}" maxlength="40" autocomplete="off" spellcheck="false" aria-label="批次名称 (Enter 保存, Esc 还原)" title="${esc(b.name)} · 点击修改">${stateTag}</div>
    <div class="bb-item bb-item--wearer"><span class="bb-k">穿戴者</span><span class="bb-v">${esc(b.wearer)}</span></div>
    <div class="bb-item bb-item--device"><span class="bb-k">输入设备</span><span class="bb-v">${esc(b.device)}</span></div>
    ${segId ? `<div class="bb-item bb-item--seg"><span class="bb-k">录制编号</span><span class="bb-v res__code" title="${esc(segId)}"><span class="seg-t">${esc((segId.match(/^\d{8}_(\d{6}_)/) || ["", ""])[1])}</span>${esc(segId.slice(-8))}</span><button type="button" class="bb-copy" data-act="copy" data-text="${esc(segId)}" data-k="bb-copy" aria-label="复制录制编号" title="复制录制编号">${icon("copy", "ico--sm")}</button></div>` : ""}
    <span class="bb-spacer"></span>
    ${progress(b)}
    <div class="bb-counts"><span class="tag${b.redo ? " tag--err" : ""}">待重采 ${b.redo}</span><span class="tag${b.deferred ? " tag--warn" : ""}">待补记 ${b.deferred}</span></div>
    <button type="button" class="btn btn--secondary btn--sm" data-act="cmd" data-cmd="wizard_open" data-k="bb-end"${attr(b.endBlocked, "disabled")}${attr(b.endBlocked, "title", b.endBlocked)}>${b.trial ? "结束体验" : "结束批次"}</button>`;
}
