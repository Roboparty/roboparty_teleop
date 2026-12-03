import { actionButton, attr, esc, icon, ICON, spin } from "./markup.js";

// 输入设备: 横排设备卡, 单选. 选中卡显示连接状态, 未选卡显示设备说明.
const DEVICE_OPTS = [
  { id: "pnlink", name: "PN-Link", icon: "mocap", sub: "动捕服 + 手套 · 需标定" },
  { id: "pico", name: "PICO", icon: "headset", sub: "头显 + 手柄 · 头显内校准" },
];
function deviceList(d, idp) {
  const status = (o) => {
    if (d.value !== o.id) return `<span class="dev__sub">${esc(o.sub)}</span>`;
    if (d.state === "connecting") return `<span class="dev__sub dev__sub--busy">${spin}正在连接…</span>`;
    if (d.ok) return `<span class="dev__sub dev__sub--ok"><i class="dev__dot" aria-hidden="true"></i>已连接</span>`;
    if (d.state === "connected") return `<span class="dev__sub dev__sub--warn"><i class="dev__dot" aria-hidden="true"></i>已连接 · 数据不完整</span>`;
    return `<span class="dev__sub">${esc(o.sub)}</span>`;
  };
  return `<div class="dev-list" role="radiogroup" aria-label="输入设备">${DEVICE_OPTS.map((o) => `<button type="button" class="dev" role="radio" aria-checked="${d.value === o.id}" data-act="device" data-device="${o.id}" data-k="${idp}dev-${o.id}"${attr(d.locked, "disabled")}>
      <span class="dev__ico">${icon(o.icon, "ico--lg")}</span>
      <span class="dev__txt"><span class="dev__name">${esc(o.name)}</span>${status(o)}</span>
      <span class="dev__radio" aria-hidden="true"></span></button>`).join("")}</div>`;
}
function auxList(aux) {
  const word = { connected: "已连接", disconnected: "连接断开" };
  const tone = { connected: "is-ok", disconnected: "is-err" };
  return `<div class="dev-aux"><span class="dev-aux__k">辅助设备 <span class="dev-aux__hint">自动识别</span></span>
    ${aux.map((a) => `<span class="dev-aux__item ${tone[a.state] || ""}"><i class="dev__dot" aria-hidden="true"></i><b>${esc(a.name)}</b><span>${word[a.state] || "未连接"}</span></span>`).join("")}</div>`;
}

export function renderChecklist(v, { open = null, active = null, inDialog = false } = {}) {
  // 状态色: 已通过为绿, 选中且未通过为蓝, 其余未通过 (含被阻塞) 为橙. 连接线从本项颜色渐变到下一项颜色.
  // 状态不再以文字标签显示, 只由颜色表达; 状态文字仅留给读屏 (.sr-only).
  const tone = (c) => (c.pass ? "ok" : active === c.id ? "active" : "warn");
  const tones = v.checks.map(tone);
  const STATUS_TEXT = { ok: "已通过", active: "进行中", warn: "待处理" };
  const items = v.checks.map((c, i) => {
    const state = c.pass ? "pass" : c.blocked ? "blocked" : "fail";
    const expanded = inDialog || c.id === open;
    const idp = inDialog ? "dlg-" : "";
    const statusIcon = c.pass ? icon("check", "ico--sm") : `${c.no}`;
    let body = "";
    if (expanded) {
      const parts = [];
      if (c.blocked) parts.push(`<p class="help">${esc(c.blocked)}</p>`);
      if (c.problem) parts.push(`<p class="cl-problem${c.problem.processing ? " is-busy" : ""}">${c.problem.processing ? spin : ""}${c.problem.object ? `<b>${esc(c.problem.object)}</b> ` : ""}${esc(c.problem.text)}</p>`);
      if (c.pass && c.summary && !c.check && !c.deviceSelect) parts.push(`<p class="help">${esc(c.summary)}</p>`);
      if (c.deviceSelect) {
        const d = c.deviceSelect;
        parts.push(deviceList(d, idp));
        parts.push(`<p class="help">${esc(d.locked ? d.lockReason : "二选一. 更换设备后, 标定与预览核对需重新完成.")}</p>`);
        parts.push(auxList(c.aux));
      }
      if (c.check) parts.push(`<label class="check"><input type="checkbox" data-act="check" data-field="${esc(c.check.field)}" data-k="${idp}chk-${c.id}"${attr(c.check.checked, "checked")}><span>${esc(c.check.label)}</span></label>`);
      if (c.hint) parts.push(`<p class="help">${esc(c.hint)}</p>`);
      if (c.actions && c.actions.length) parts.push(`<div class="cl-actions">${c.actions.map((a) => actionButton(a, `btn ${a.primary ? "btn--primary" : "btn--secondary"}`)).join("")}</div>`);
      body = `<div class="cl-body" id="${idp}cl-body-${c.id}">${parts.join("")}</div>`;
    }
    const isActive = active === c.id;
    const t = tones[i];
    const statusText = c.blocked && !c.pass ? "等待前置" : STATUS_TEXT[t];
    return `<li class="cl-item cl-item--${state} cl-tone--${t}${tones[i + 1] ? ` cl-next--${tones[i + 1]}` : ""}${isActive ? " is-active" : ""}${expanded ? " is-open" : ""}" data-cl="${c.id}"${attr(isActive, "aria-current", "step")}>
      <button type="button" class="cl-head" aria-expanded="${expanded}" aria-controls="${idp}cl-body-${c.id}" data-act="ui" data-ui="cl-toggle" data-id="${c.id}" data-pass="${c.pass}" data-k="${idp}cl-${c.id}"${attr(inDialog, "disabled")}>
        <span class="cl-status" aria-hidden="true">${statusIcon}</span>
        <span class="cl-name">${esc(c.name)}</span><span class="sr-only">, ${statusText}</span>
        <span class="cl-method">${esc(c.method)}</span>
        <span class="cl-summary">${esc(expanded && (c.blocked || (c.pass && !c.check && !c.deviceSelect)) ? "" : c.pass ? c.summary : c.blocked || "")}</span>
        ${inDialog ? "" : `<svg class="ico cl-chev" viewBox="0 0 24 24" aria-hidden="true">${ICON.chevron}</svg>`}
      </button>${body}</li>`;
  }).join("");
  if (inDialog) return `<ol class="cl">${items}</ol>`;
  return `<section class="card checklist" aria-labelledby="cl-title">
    <header class="card__head"><h3 class="card__title" id="cl-title">准备清单</h3><span class="spacer"></span><span class="cl-count tnum${v.passCount === v.checks.length ? " cl-count--done" : ""}">已通过 <span><b>${v.passCount}</b> / ${v.checks.length}</span><span class="cl-meter" aria-hidden="true"><span style="width:${Math.round((v.passCount / v.checks.length) * 100)}%"></span></span></span></header>
    <p class="help">全部通过后自动进入就绪, 不需要额外的"完成"按钮.</p>
    <ol class="cl">${items}</ol>
  </section>`;
}
