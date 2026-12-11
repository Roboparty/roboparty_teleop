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
const sub = (text, tone = "", showSpinner = tone === "busy") =>
  `<span class="dev__sub${tone ? ` dev__sub--${tone}` : ""}">${showSpinner ? spin : tone ? '<i class="dev__dot" aria-hidden="true"></i>' : ""}${esc(text)}</span>`;

// 板端服务启停与检查面板 (准备清单第 2 项): 仅展示状态胶囊与操作按钮, 异常详情与日志路径统一写入底部"最近操作".
function boardServicesPanel(bs, idp, readOnly) {
  const isStarting = bs.busyAction === "start";
  const isStopping = bs.busyAction === "stop";
  const isChecking = bs.busyAction === "check";
  const isRunning = bs.state === "running" && !isStarting && !isStopping;
  const isErr = bs.state === "unknown" && !bs.busy;
  const pillCls = isStarting || isStopping || isChecking ? "board-svc__pill is-busy"
    : isRunning ? "board-svc__pill is-ok"
    : isErr ? "board-svc__pill is-err"
    : "board-svc__pill is-warn";
  const aliveCount = (bs.sessions || []).filter((s) => s.alive).length;
  const totalCount = (bs.sessions || []).length || 4;
  const stateLabel = isStarting ? "正在启动…"
    : isStopping ? "正在停止…"
    : isChecking ? "正在检查…"
    : bs.state === "running" ? `运行中 (${aliveCount}/${totalCount})`
    : bs.state === "partial" ? `部分残留 (${aliveCount}/${totalCount})`
    : bs.state === "stopped" ? "未启动 (SSH 已连通)"
    : "SSH 未连通";
  const showStop = bs.state === "running" || bs.state === "partial" || bs.canStop || isStopping;
  return `<div class="robot-ctrl board-svc" aria-label="板端服务状态">
    <div class="pico-svc__head">
      <span class="${pillCls}"><i class="dev__dot" aria-hidden="true"></i><span>板端服务 · ${esc(stateLabel)}</span></span>
    </div>
    ${!readOnly ? `<div class="robot-ctrl__row">
      <button type="button" class="btn btn--primary btn--sm${isStarting ? " is-busy" : ""}" data-act="ui" data-ui="board-start-open" data-k="${idp}bs-start"${attr(!bs.canStart || bs.busy, "disabled")}${attr(bs.startReason, "title", bs.startReason)}>
        ${isStarting ? `${spin}正在启动板端服务…` : "启动板端服务"}
      </button>
      <button type="button" class="btn btn--secondary btn--sm${isChecking ? " is-busy" : ""}" data-act="cmd" data-cmd="board_services_check" data-k="${idp}bs-check"${attr(bs.busy, "disabled")}>
        ${isChecking ? spin : ""}重新检查
      </button>
      ${showStop ? `<button type="button" class="btn btn--danger btn--sm${isStopping ? " is-busy" : ""}" data-act="cmd" data-cmd="board_services_stop" data-k="${idp}bs-stop"${attr(!bs.canStop || bs.busy, "disabled")} title="${esc(bs.stopReason || "停止板端全部 teleop/capture 会话")}">
        ${isStopping ? `${spin}正在停止…` : "停止板端服务"}
      </button>` : ""}
    </div>` : ""}
  </div>`;
}

// 输入设备
const DEVICE_OPTS = [
  { id: "pnlink", name: "PN-Link", icon: "mocap", sub: "动捕服 + 手套 · 需标定" },
  { id: "pico", name: "PICO", icon: "headset", sub: "头显 + 手柄 · 头显内校准" },
];
function deviceList(d, ps, idp, readOnly) {
  const status = (o) => {
    const isPico = o.id === "pico";
    const picoStarting = isPico && ps && (ps.busyAction === "start" || ps.state === "starting");
    const picoButtonBusy = !readOnly && isPico && ps && (ps.busy || ps.state === "starting");
    if (picoStarting) return sub("正在启动 PC Service…", "busy", readOnly);
    if (d.state === "connecting") return sub("正在连接…", "busy", !picoButtonBusy);
    if (d.ok) return sub("已连接", "ok");
    if (d.state === "connected") return sub("已连接 · 数据不完整", "warn");
    return sub("启动失败或已断开", "warn");
  };
  return optionList({ label: "输入设备", opts: DEVICE_OPTS, value: d.value, locked: d.locked || readOnly, status, act: "device", idp });
}

// PICO XRoboToolkit PC Service 状态面板 (与生产 ChecklistCard.tsx PicoServicePanel 一致).
function picoServicePanel(ps, idp, readOnly) {
  const isStarting = ps.busyAction === "start" || ps.state === "starting";
  const isRunning = ps.state === "running" && !isStarting;
  const isErr = ps.state === "failed" || ps.state === "not_installed";
  const pillCls = isRunning ? "board-svc__pill is-ok"
    : isErr ? "board-svc__pill is-err"
    : isStarting ? "board-svc__pill is-busy"
    : "board-svc__pill is-warn";
  const stateLabel = isStarting ? "正在启动…"
    : isRunning ? (ps.managedByApp ? "运行中 · 应用已拉起" : "运行中")
    : ps.state === "not_installed" ? "未安装"
    : ps.state === "failed" ? "启动失败"
    : ps.state === "stopped" ? "未运行"
    : "状态未知";
  const startLabel = isStarting ? "正在启动 PC Service…" : isErr ? "重试启动 PC Service" : "启动 PC Service";
  const [recommendedIp, ...alternateIps] = ps.pcServerIps || [];
  return `<div class="robot-ctrl pico-svc" aria-label="PICO PC Service 状态">
    <div class="pico-svc__head">
      <span class="${pillCls}"><i class="dev__dot" aria-hidden="true"></i><span>XRoboToolkit PC Service · ${esc(stateLabel)}</span></span>
      ${recommendedIp ? `<span class="board-svc__pill pico-svc__ip" title="在头显的 PC Server 设置中优先尝试此地址"><span>推荐 PC Server IP</span> <code>${esc(recommendedIp)}</code></span>` : ""}
    </div>
    ${alternateIps.length ? `<div class="pico-svc__head"><span class="help">备用 IP</span>${alternateIps.map((ip) => `<span class="board-svc__pill pico-svc__ip"><code>${esc(ip)}</code></span>`).join("")}</div>` : ""}
    ${!recommendedIp ? `<p class="help">未检测到可推荐的地址，请确认采集机和头显已接入同一局域网。</p>` : ""}
    ${!readOnly ? `<div class="robot-ctrl__row">
      ${(!isRunning || isStarting) ? `<button type="button" class="btn btn--primary btn--sm${isStarting ? " is-busy" : ""}" data-act="cmd" data-cmd="pico_service_start" data-k="${idp}pico-start"${attr(!ps.canStart || ps.busy, "disabled")}${attr(ps.startReason || ps.message, "title", ps.startReason || ps.message)}>
        ${isStarting ? spin : ""}${esc(startLabel)}
      </button>` : ""}
      <button type="button" class="btn btn--secondary btn--sm${ps.busyAction === "check" ? " is-busy" : ""}" data-act="cmd" data-cmd="pico_service_check" data-k="${idp}pico-check"${attr(ps.busy, "disabled")}>
        ${ps.busyAction === "check" ? spin : ""}重新检查
      </button>
    </div>` : ""}
  </div>`;
}

// 机器人使能方式: 网页分步使能 (白名单 Trigger + 现场确认) / 板端人工使能 (手柄使能 + 本页确认).
const ENABLE_OPTS = [
  { id: "web", name: "网页使能", icon: "laptop", sub: "分步调用板端服务 + 现场人工确认" },
  { id: "board", name: "板端人工使能", icon: "cpu", sub: "由板端操作员手柄使能, 本页确认" },
];
function enableList(e, idp, readOnly) {
  const status = (o) => o.id === "web"
    ? (e.busy ? sub("正在下发服务…", "busy", false) : e.ok ? sub("已人工确认", "ok") : sub("待分步下发并现场确认", "warn"))
    : (e.ok ? sub("已确认", "ok") : sub("等待板端操作员使能", "warn"));
  const list = optionList({ label: "机器人使能方式", opts: ENABLE_OPTS, value: e.value, locked: e.locked || readOnly, status, act: "robot-mode", idp });
  if (e.value !== "web" || readOnly) return list;
  const normalBtns = (e.controls || []).filter((c) => c.group === "normal");
  const stopBtns = (e.controls || []).filter((c) => c.group === "stop");
  const ctrl = `<div class="robot-ctrl">
    <div class="robot-ctrl__row">${normalBtns.map((btn) => `<button type="button" class="btn btn--primary btn--sm${btn.busy ? " is-busy" : ""}" data-act="robot-ctrl" data-action="${esc(btn.action)}" data-k="${idp}rctrl-${esc(btn.action)}"${attr(!btn.enabled || btn.busy, "disabled")}${attr(btn.reason, "title", btn.reason)}>${btn.busy ? spin : ""}${esc(btn.label)}</button>`).join("")}</div>
    ${stopBtns.length ? `<div class="robot-ctrl__row">${stopBtns.map((btn) => `<button type="button" class="btn btn--danger btn--sm${btn.busy ? " is-busy" : ""}" data-act="robot-ctrl" data-action="${esc(btn.action)}" data-k="${idp}rctrl-${esc(btn.action)}"${attr(!btn.enabled || btn.busy, "disabled")} title="${esc(btn.reason || "独立通道, 不等于急停")}">${btn.busy ? spin : ""}${esc(btn.label)}</button>`).join("")}</div>` : ""}
  </div>`;
  return list + ctrl;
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
      if (c.pass && c.summary && !c.check && !c.deviceSelect && !c.enableSelect && !c.boardServices) parts.push(`<p class="help">${esc(c.summary)}</p>`);
      if (c.boardServices) {
        if (c.pass && c.summary) parts.push(`<p class="help">${esc(c.summary)}</p>`);
        parts.push(boardServicesPanel(c.boardServices, idp, inDialog));
      }
      // 复查窗口只读: 不能在这里改选择, 取消勾选或发起操作 (需要重做时用"更多"里的重新标定 / 更换穿戴者).
      if (c.deviceSelect) {
        const d = c.deviceSelect;
        parts.push(deviceList(d, c.picoService, idp, inDialog));
        if (c.picoService) parts.push(picoServicePanel(c.picoService, idp, inDialog));
        if (!inDialog) parts.push(`<p class="help">${esc(d.locked ? d.lockReason : "二选一. 更换设备后, 标定与预览核对需重新完成.")}</p>`);
        parts.push(auxList(c.aux));
      }
      if (c.enableSelect) parts.push(enableList(c.enableSelect, idp, inDialog));
      if (c.check) parts.push(`<label class="check"><input type="checkbox" data-act="check" data-field="${esc(c.check.field)}" data-k="${idp}chk-${c.id}"${attr(c.check.checked, "checked")}${attr(inDialog || c.check.disabled, "disabled")}><span>${esc(c.check.label)}</span></label>`);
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
