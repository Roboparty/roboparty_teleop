import { actionButton, attr, esc, icon, radioAttrs, spin } from "./markup.js";
import { panelHero, taskPanel, xlButton } from "./task-card.js";

// 选项卡 (单选): 输入设备 / 机器人使能方式共用. 选中卡显示当前状态, 未选卡显示选项说明.
function optionList({ label, opts, value, locked, status, act, idp }) {
  const hasValue = opts.some((o) => o.id === value);
  return `<div class="dev-list" role="radiogroup" aria-label="${esc(label)}">${opts.map((o, i) => `<button type="button" class="dev"${radioAttrs(value === o.id, hasValue ? value === o.id : i === 0)} data-act="${act}" data-${act === "device" ? "device" : "mode"}="${o.id}" data-k="${idp}${act}-${o.id}"${attr(locked, "disabled")}>
      <span class="dev__ico">${icon(o.icon, "ico--lg")}</span>
      <span class="dev__txt"><span class="dev__name">${esc(o.name)}</span>${value === o.id ? status(o) : `<span class="dev__sub">${esc(o.sub)}</span>`}</span>
      <span class="dev__radio" aria-hidden="true"></span></button>`).join("")}</div>`;
}
const sub = (text, tone = "") => `<span class="dev__sub${tone ? ` dev__sub--${tone}` : ""}">${tone === "busy" ? spin : tone ? '<i class="dev__dot" aria-hidden="true"></i>' : ""}${esc(text)}</span>`;

// 输入设备
const DEVICE_OPTS = [
  { id: "pnlink", name: "PN-Link", icon: "mocap", sub: "动捕服 + 手套 · 需标定" },
  { id: "pico", name: "PICO", icon: "headset", sub: "头显 + 手柄 · 头显内校准" },
];
function deviceList(d, idp) {
  const status = (o) => d.state === "connecting" ? sub("正在连接…", "busy")
    : d.ok ? sub("已连接", "ok")
    : d.state === "connected" ? sub("已连接 · 数据不完整", "warn")
    : sub(o.sub);
  return optionList({ label: "输入设备", opts: DEVICE_OPTS, value: d.value, locked: d.locked, status, act: "device", idp });
}

// 机器人使能方式: 网页下发使能 (主动) / 等待板端操作员使能 (人工).
const ENABLE_OPTS = [
  { id: "web", name: "网页使能", icon: "laptop", sub: "由本页下发使能并启动推理" },
  { id: "board", name: "板端人工使能", icon: "cpu", sub: "由板端操作员手动使能, 本页确认" },
];
function enableList(e, idp, readOnly) {
  const status = (o) => o.id === "web"
    ? (e.busy ? sub("正在使能…", "busy") : e.ok ? sub("已使能 · 推理中", "ok") : sub("未使能", "warn"))
    : (e.ok ? sub("已确认", "ok") : sub("等待板端操作员使能", "warn"));
  const list = optionList({ label: "机器人使能方式", opts: ENABLE_OPTS, value: e.value, locked: e.locked || readOnly, status, act: "robot-mode", idp });
  const action = e.value === "web" && !e.ok && !readOnly
    ? `<div class="cl-actions"><button type="button" class="btn btn--primary${e.busy ? " is-busy" : ""}" data-act="cmd" data-cmd="robot_enable" data-k="${idp}act-robot_enable"${attr(e.busy, "disabled")}>${e.busy ? `${spin}正在使能…` : "下发使能"}</button></div>`
    : "";
  return list + action;
}
function auxList(aux) {
  const word = { connected: "已连接", disconnected: "连接断开" };
  const tone = { connected: "is-ok", disconnected: "is-err" };
  return `<div class="dev-aux"><span class="dev-aux__k">辅助设备 <span class="dev-aux__hint">自动识别</span></span>
    ${aux.map((a) => `<span class="dev-aux__item ${tone[a.state] || ""}"><i class="dev__dot" aria-hidden="true"></i><b>${esc(a.name)}</b><span>${word[a.state] || "未连接"}</span></span>`).join("")}</div>`;
}

export function renderChecklist(v, { open = null, active = null, inDialog = false, canContinue = false, next = null, busy = false } = {}) {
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
      // 输入设备: 设备列表已逐项显示连接状态, 主页面不再重复问题文案, 避免展开后卡片过长.
      if (c.problem && !(c.deviceSelect && !inDialog)) {
        const message = `${c.problem.object ? `<b>${esc(c.problem.object)}</b> ` : ""}${esc(c.problem.text)}`;
        parts.push(`<p class="cl-problem${c.problem.processing ? " is-busy" : ""}">${c.problem.processing ? spin : ""}${inDialog ? message : `<span>${message}</span>`}</p>`);
      }
      if (c.pass && c.summary && !c.check && !c.deviceSelect && !c.enableSelect) parts.push(`<p class="help">${esc(c.summary)}</p>`);
      // 复查窗口只读: 不能在这里改选择, 取消勾选或发起操作 (需要重做时用"更多"里的重新标定 / 更换穿戴者).
      if (c.deviceSelect) {
        const d = c.deviceSelect;
        parts.push(deviceList({ ...d, locked: d.locked || inDialog }, idp));
        if (!inDialog) parts.push(`<p class="help">${esc(d.locked ? d.lockReason : "二选一. 更换设备后, 标定与预览核对需重新完成.")}</p>`);
        parts.push(auxList(c.aux));
      }
      if (c.enableSelect) parts.push(enableList(c.enableSelect, idp, inDialog));
      if (c.check) parts.push(`<label class="check"><input type="checkbox" data-act="check" data-field="${esc(c.check.field)}" data-k="${idp}chk-${c.id}"${attr(c.check.checked, "checked")}${attr(inDialog, "disabled")}><span>${esc(c.check.label)}</span></label>`);
      if (c.hint && !inDialog) parts.push(`<p class="help">${esc(c.hint)}</p>`);
      if (c.actions && c.actions.length && !inDialog) parts.push(`<div class="cl-actions">${c.actions.map((a) => actionButton(a, `btn ${a.primary ? "btn--primary" : "btn--secondary"}`)).join("")}</div>`);
      body = `<div class="cl-body" id="${idp}cl-body-${c.id}">${parts.join("")}</div>`;
    } else {
      body = `<div id="${idp}cl-body-${c.id}" hidden></div>`;
    }
    const isActive = active === c.id;
    const t = tones[i];
    const statusText = c.blocked && !c.pass ? "等待前置" : STATUS_TEXT[t];
    const summary = expanded && (c.blocked || (c.pass && !c.check && !c.deviceSelect && !c.enableSelect)) ? "" : c.pass ? c.summary : c.blocked || "";
    return `<li class="cl-item cl-item--${state} cl-tone--${t}${tones[i + 1] ? ` cl-next--${tones[i + 1]}` : ""}${isActive ? " is-active" : ""}${expanded ? " is-open" : ""}" data-cl="${c.id}"${attr(isActive, "aria-current", "step")}>
      <button type="button" class="cl-head" aria-expanded="${expanded}" aria-controls="${idp}cl-body-${c.id}" data-act="ui" data-ui="cl-toggle" data-id="${c.id}" data-pass="${c.pass}" data-k="${idp}cl-${c.id}"${attr(inDialog, "disabled")}>
        <span class="cl-status" aria-hidden="true">${statusIcon}</span>
        <span class="cl-name">${esc(c.name)}</span><span class="sr-only">, ${statusText}</span>
        <span class="cl-method">${esc(c.method)}</span><span class="cl-summary">${esc(summary)}</span>
        ${inDialog ? "" : icon("chevron", "cl-chev")}
      </button>${body}</li>`;
  }).join("");
  if (inDialog) return `<ol class="cl">${items}</ol>`;
  return taskPanel({
    cls: "checklist", labelledby: "cl-title", footCls: "checklist__foot",
    head: panelHero({
      id: "cl-title", title: "准备清单",
      aside: `<div class="cl-count tnum${v.passCount === v.checks.length ? " cl-count--done" : ""}">
        <span id="cl-progress-label">已通过 <b>${v.passCount}</b> / ${v.checks.length}</span>
        <progress class="cl-meter" value="${v.passCount}" max="${v.checks.length}" aria-labelledby="cl-progress-label"></progress>
      </div>`,
    }),
    body: `<ol class="cl">${items}</ol>`,
    // 未就绪时没有主按钮 (各项自带操作); 全部通过后底部出现"进入批次前检查",
    // 体验一段时为"开始体验" (跳过批次前检查, 开始后直接进入单段采集流程).
    foot: !canContinue ? ""
      : next === "trial" ? xlButton({ label: "开始体验", lead: icon("play", "ico--fill"), busy, disabled: busy, attrs: ' data-act="ui" data-ui="trial-start" data-k="cl-continue"' })
      : xlButton({ label: "进入批次前检查", lead: icon("next", "ico--lead"), attrs: ' data-act="ui" data-ui="cl-continue" data-k="cl-continue"' }),
  });
}
