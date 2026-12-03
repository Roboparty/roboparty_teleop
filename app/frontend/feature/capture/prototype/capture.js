// 采集页渲染与交互. 只渲染 MockBackend.view() 给出的视图, 不做业务判断 (app/README.md 5.4).
// 无依赖, 普通脚本, 提供全局对象 CapturePage.
// 渲染方式: 每个区域生成 HTML 字符串, 与上次相同则不动 DOM; 计时, 遥测读数等高频数字通过 [data-live] 单独刷新.

const CapturePage = (() => {
  "use strict";

  const B = MockBackend;
  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const attr = (cond, name, value = "") => (cond ? ` ${name}${value !== "" ? `="${esc(value)}"` : ""}` : "");

  // 线性图标 (24 px 网格, Lucide 风格, ISC 许可).
  const ICON = {
    check: '<path d="M20 6 9 17l-5-5"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    error: '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    edit: '<path d="M12 20h9"/><path d="M16.38 3.62a1 1 0 0 1 3 3L7.37 18.64a2 2 0 0 1-.86.5l-2.87.84a.5.5 0 0 1-.62-.62l.84-2.87a2 2 0 0 1 .5-.86z"/>',
    copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    expand: '<path d="M15 3h6v6"/><path d="m21 3-7 7"/><path d="M9 21H3v-6"/><path d="m3 21 7-7"/>',
    close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    maximize: '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/>',
    flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>',
    list: '<path d="M3 12h.01"/><path d="M3 18h.01"/><path d="M3 6h.01"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M8 6h13"/>',
    mocap: '<circle cx="12" cy="4.5" r="2"/><path d="M12 7.5v6"/><path d="m6 9.5 6-1.5 6 1.5"/><path d="m8.5 21 3.5-7.5 3.5 7.5"/>',
    headset: '<path d="M3 9.5A2.5 2.5 0 0 1 5.5 7h13A2.5 2.5 0 0 1 21 9.5v5a2.5 2.5 0 0 1-2.5 2.5h-3.2l-1.8-2.4a1.9 1.9 0 0 0-3 0L8.7 17H5.5A2.5 2.5 0 0 1 3 14.5z"/>',
    eye: '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
    // 左栏任务卡的分区图标与资源图例.
    hardDrive: '<path d="M22 12H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><path d="M6 16h.01"/><path d="M10 16h.01"/>',
    cpu: '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>',
    folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    cloudUpload: '<path d="M12 13v8"/><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="m8 17 4-4 4 4"/>',
    laptop: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
    film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
    history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    clipboard: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
    play: '<path d="M6 4.5v15a1 1 0 0 0 1.52.85l12-7.5a1 1 0 0 0 0-1.7l-12-7.5A1 1 0 0 0 6 4.5z"/>',
    chevronRight: '<path d="m9 18 6-6-6-6"/>',
    timer: '<path d="M10 2h4"/><path d="m12 14 3-3"/><circle cx="12" cy="14" r="8"/>',
    hash: '<path d="M4 9h16"/><path d="M4 15h16"/><path d="M10 3 8 21"/><path d="M16 3l-2 18"/>',
    steps: '<path d="M10 12h11"/><path d="M10 18h11"/><path d="M10 6h11"/><path d="M4 10h2"/><path d="M4 6h1v4"/><path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>',
    next: '<circle cx="12" cy="12" r="10"/><path d="m12 16 4-4-4-4"/><path d="M8 12h8"/>',
    shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    save: '<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>',
    database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
    radio: '<path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9"/><path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5"/><circle cx="12" cy="12" r="2"/><path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5"/><path d="M19.1 4.9C23 8.8 23 15.1 19.1 19"/>',
  };
  const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICON[name]}</svg>`;
  const spin = '<span class="spin" aria-hidden="true"></span>';
  const TONE = { success: "is-ok", warn: "is-warn", error: "is-err", primary: "is-primary", busy: "is-busy", neutral: "" };

  // ---------- 页面本地状态: 只放未提交的输入和展开状态, 业务状态都在后端 ----------
  const ui = {
    cl: null, // 准备清单 (手风琴, 同时只展开一项): null = 自动展开第一个未完成项; { id, pass, first } = 用户点击后的选择
    menu: null, // "more" | "mark"
    logFilter: "all", // 最近操作: "all" | "attn" (仅警告与错误)
    float: false, // 展开预览 (居中, 页面其余部分压暗) 是否打开
    review: { key: null, completion: null, wearer: null, tags: [], note: "" },
    precheck: { key: null, task: "", target: "" },
    edit: null, // 批次条就地编辑: { field, value }
    dialog: null, // { type: "confirm" | "recheck" | "wearer", ... }
    lastMode: null,
    lastBatchState: null,
  };

  let view = B.view();
  const prev = new Map();

  // 只在内容变化时替换, 并恢复焦点与光标.
  function patch(el, html) {
    if (prev.get(el) === html) return false;
    prev.set(el, html);
    const active = document.activeElement;
    const key = active && el.contains(active) ? active.getAttribute("data-k") : null;
    const sel = key && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
    el.innerHTML = html;
    if (key) {
      const next = el.querySelector(`[data-k="${CSS.escape(key)}"]`);
      if (next && !next.disabled) {
        next.focus({ preventScroll: true });
        if (sel && "setSelectionRange" in next) try { next.setSelectionRange(sel[0], sel[1]); } catch (_) { /* number 输入不支持 */ }
      }
    }
    return true;
  }

  // ===================== 状态栏 (全局状态栏的简化版, 位于批次条之上) =====================
  function pill({ k, text, tone, cls = "", act, title, extra = "" }) { // 键 (.k) 为次文字, 值 (.v) 为正文色; 不加粗, 状态由颜色表达
    const tag = act ? "button" : "span";
    const toneCls = TONE[tone] || "";
    const lead = tone === "busy" ? spin : `<span class="sb-dot" aria-hidden="true"></span>`;
    return `<${tag} class="sb-pill ${toneCls} ${cls}"${act ? ` type="button" ${act}` : ""}${attr(title, "title", title)}>${lead}${k ? `<span class="k">${esc(k)}</span>` : ""}<span class="v">${esc(text)}</span>${extra}</${tag}>`;
  }
  function renderStatusbar(v) {
    const sb = v.statusbar;
    const rec = sb.recording;
    const recExtra = rec.timer ? ` <span class="tnum${rec.stale ? " is-stale" : ""}" data-live="rec-elapsed">00:00</span>` : "";
    const readyAct = `data-act="ui" data-ui="recheck" data-k="sb-ready"`;
    return `<div class="sb" role="group" aria-label="全局状态栏">
      ${pill({ text: sb.ready.text, tone: sb.ready.tone, cls: "sb-pill--lead", act: readyAct, title: "点击查看全部检查项" })}
      <span class="sb-sep" aria-hidden="true"></span>
      ${pill({ k: "机器人", text: sb.robot.text, tone: sb.robot.tone })}
      ${pill({ k: sb.input.name, text: sb.input.text, tone: sb.input.tone })}
      ${sb.aux ? pill({ k: sb.aux.name, text: sb.aux.text, tone: sb.aux.tone }) : ""}
      ${pill({ k: "遥操作", text: sb.teleop.text, tone: sb.teleop.tone })}
      ${pill({ k: "录制", text: rec.text, tone: rec.tone, extra: recExtra })}
      ${pill({ k: "遥测", text: sb.telemetry.text, tone: sb.telemetry.tone })}
      <span class="sb-sep" aria-hidden="true"></span>
      <span class="sb-switch${sb.publish.on ? "" : " is-off"}" title="是否向机器人发送目标, 不等于停机">
        <span id="sb-publish-label">发布许可</span>
        <button type="button" class="switch" role="switch" aria-checked="${sb.publish.on}" aria-labelledby="sb-publish-label" data-act="cmd" data-cmd="publish_toggle" data-k="sb-publish"${attr(sb.publish.processing, "disabled")}></button>
        <span>${sb.publish.on ? "开" : "关"}</span>
      </span>
      <span class="sb-spacer" aria-hidden="true"></span>
      <button type="button" class="sb-pill sb-pill--nav" data-act="nav-closed" data-target="任务中心">${icon("list", "ico--sm")}任务中心</button>
      <button type="button" class="sb-pill sb-pill--nav" data-act="nav-closed" data-target="数据页的待处理标签" title="待回传 + 待质检 + 待补记 + 可清理">待办 <span class="sb-count">${sb.todo}</span></button>
    </div>`;
  }

  // ===================== 告警条 =====================
  function actionButton(a, cls = "btn btn--secondary btn--sm") {
    if (a.act === "cmd") return `<button type="button" class="${cls}" data-act="cmd" data-cmd="${esc(a.cmd)}"${a.confirm ? ' data-confirm="1"' : ""} data-k="act-${esc(a.cmd)}">${esc(a.label)}${(a.keys || []).map((k) => ` <kbd>${esc(k.key)}</kbd>`).slice(0, 1).join("")}</button>`;
    if (a.act === "nav-closed") return `<button type="button" class="${cls}" data-act="nav-closed" data-target="${esc(a.target)}">${esc(a.label)}</button>`;
    if (a.act === "ui") return `<button type="button" class="${cls}" data-act="ui" data-ui="${esc(a.ui)}">${esc(a.label)}</button>`;
    return "";
  }
  function renderBanners(v) {
    return v.banners.map((b) => `<div class="banner banner--${b.level}" role="${b.level === "error" ? "alert" : "status"}">
      ${icon(b.level === "error" ? "error" : "alert", "ico--lg")}
      <div class="banner__body">
        <p class="banner__text"><b>${esc(b.object)}</b> ${esc(b.problem)}${b.liveAge ? ` <span class="tnum">(距今 <span data-live="fault-age">—</span>)</span>` : ""}</p>
        <p class="banner__next">${esc(b.next)}</p>
      </div>
      ${b.actions && b.actions.length ? `<div class="banner__actions">${b.actions.map((a) => actionButton(a)).join("")}</div>` : ""}
    </div>`).join("");
  }

  // ===================== 批次条 =====================
  function renderBatchbar(v) {
    const b = v.batch;
    const bar = $("#cp-batchbar");
    bar.classList.toggle("cp-batchbar--empty", !b);
    if (!b) return `<h3 class="bb-title">批次</h3><span class="bb-empty">${icon("info", "ico--sm")}就绪后自动创建 (日期 + 场次), 无需手动创建.</span>`;
    const editing = (f) => ui.edit && ui.edit.field === f;
    const editor = (f, label) => `<input class="bb-input" data-k="edit-${f}" data-input="edit" aria-label="${label}" value="${esc(ui.edit.value)}">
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

  // ===================== 预览 =====================
  function previewSvg(p) {
    const cls = ["pv-fig"];
    return `<svg viewBox="76 0 360 270" role="img" aria-label="人体骨架与机器人目标示意">
      <g class="pv-fig pv-human">
        <circle cx="150" cy="62" r="18"/>
        <path d="M150 80v86"/>
        <path class="arm-l" d="M150 96l-44 40"/>
        <path class="arm-r" d="M150 96l44 40"/>
        <path d="M150 166l-26 68M150 166l26 68"/>
        <text class="pv-caption" x="150" y="258" text-anchor="middle">人体骨架${p.human ? "" : " (无数据)"}</text>
      </g>
      <g class="pv-fig pv-robot">
        <rect class="solid" x="324" y="40" width="32" height="30" rx="7"/>
        <rect class="solid" x="314" y="78" width="52" height="82" rx="9"/>
        <path class="arm-l" d="M314 100l-30 46"/>
        <path class="arm-r" d="M366 100l30 46"/>
        <path d="M328 160l-4 74M352 160l4 74"/>
        <text class="pv-caption pv-caption--robot" x="340" y="258" text-anchor="middle">机器人目标</text>
      </g>
    </svg>`;
  }
  function previewStageInner(p) {
    return `${previewSvg(p)}
        ${p.publishOff ? `<div class="pv-overlay" role="status">${icon("alert")}发布许可已关闭: 目标不会发给机器人</div>` : ""}
        ${!p.human ? `<div class="pv-empty">尚未连接输入设备, 暂无人体数据</div>` : ""}`;
  }
  function previewClasses(p) {
    const cls = [p.human ? "pv--live" : "pv--nohuman"];
    if (p.robotFollow) cls.push("pv--follow");
    if (p.heldCh) cls.push(`pv--hold-${p.heldCh}`);
    return cls;
  }
  // 右栏预览卡: 所有模式结构相同 (标题, 画布, 说明, 实时链路), 只有放大方式不同:
  // 录制中放大为全屏 (快捷键照常可用); 其余模式展开为居中的模态预览窗 (打开期间快捷键暂停).
  // 放大只由右上角按钮触发; 画布本身用于拖动视角, 点击画布不放大.
  function renderPreview(v, { fullscreen = false, verify = false } = {}) {
    const p = v.preview;
    const cls = ["card", "pv", ...previewClasses(p)];
    if (verify) cls.push("pv--verify");
    const links = v.telemetry.map((t) => `<span class="link-pill link-pill--${t.state}"><span class="sb-dot" aria-hidden="true"></span><b>${esc(t.name)}</b> <span class="tnum" data-live="tele-${t.ch}">—</span></span>`).join("");
    const zoomBtn = fullscreen
      ? `<button type="button" class="icon-btn pv-float-btn" data-act="ui" data-ui="fullscreen" data-k="pv-full" aria-label="全屏查看预览" title="全屏查看预览 (快捷键照常可用)">${icon("maximize")}</button>`
      : `<button type="button" class="icon-btn pv-float-btn" data-act="ui" data-ui="float-open" data-k="pv-float" aria-haspopup="dialog" aria-label="展开预览" title="展开预览">${icon("expand")}</button>`;
    return `<section class="${cls.join(" ")}" aria-labelledby="pv-title">
      <header class="card__head"><h3 class="card__title" id="pv-title">实时预览 <span class="tag">只读</span></h3>${p.device ? `<span class="tag">${esc(p.device)}</span>` : ""}${verify ? `<span class="tag tag--primary">待核对</span>` : ""}<span class="spacer"></span>${zoomBtn}</header>
      <div class="pv-stage pv-stage--drag">
        ${previewStageInner(p)}
      </div>
      <p class="pv-note">${icon("info", "ico--sm")}显示的是目标, 不是机器人实际姿态</p>
      <div class="pv-links"><span class="pv-links__k" title="约 5 Hz 刷新. 任一路异常时变为错误色并写明是哪一路.">实时链路</span>${links}</div>
    </section>`;
  }

  // ===================== 准备清单 =====================
  // 第一个未完成项: 优先取未被前置项阻塞的未通过项.
  function firstPending(v) {
    return v.checks.find((c) => !c.pass && !c.blocked) || v.checks.find((c) => !c.pass) || null;
  }
  // 手风琴: 同时只展开一项. 默认展开第一个未完成项; 用户点击某项标题后展开该项 (其余收起), 再点一次收起.
  // 用户选择在情况变化后失效, 回到默认: 展开的项通过状态变化 (如刚完成, 自动推进到下一项), 或全部收起后第一个未完成项变了.
  function openId(v) {
    const u = ui.cl;
    const first = firstPending(v);
    if (u) {
      if (u.id) {
        const c = v.checks.find((x) => x.id === u.id);
        if (c && c.pass === u.pass) return u.id;
      } else if (u.first === (first && first.id)) return null;
      ui.cl = null;
    }
    return first ? first.id : null;
  }
  // 当前项: 展开中的项, 全部收起时为第一个未完成项. 只有未通过的当前项获得品牌色强调.
  function activeCheck(v) {
    const id = openId(v);
    return (id && v.checks.find((c) => c.id === id)) || firstPending(v);
  }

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

  function renderChecklist(v, { all = false, inDialog = false } = {}) {
    const active = inDialog ? null : activeCheck(v);
    const openNow = inDialog ? null : openId(v);
    // 状态色: 已通过为绿, 选中且未通过为蓝, 其余未通过 (含被阻塞) 为橙. 连接线从本项颜色渐变到下一项颜色.
    // 状态不再以文字标签显示, 只由颜色表达; 状态文字仅留给读屏 (.sr-only).
    const tone = (c) => (c.pass ? "ok" : active && active.id === c.id ? "active" : "warn");
    const tones = v.checks.map(tone);
    const STATUS_TEXT = { ok: "已通过", active: "进行中", warn: "待处理" };
    const items = v.checks.map((c, i) => {
      const state = c.pass ? "pass" : c.blocked ? "blocked" : "fail";
      const open = all || c.id === openNow;
      const idp = inDialog ? "dlg-" : "";
      const statusIcon = c.pass ? icon("check", "ico--sm") : `${c.no}`;
      let body = "";
      if (open) {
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
      const isActive = active && active.id === c.id;
      const t = tones[i];
      const statusText = c.blocked && !c.pass ? "等待前置" : STATUS_TEXT[t];
      return `<li class="cl-item cl-item--${state} cl-tone--${t}${tones[i + 1] ? ` cl-next--${tones[i + 1]}` : ""}${isActive ? " is-active" : ""}${open ? " is-open" : ""}" data-cl="${c.id}"${attr(isActive, "aria-current", "step")}>
        <button type="button" class="cl-head" aria-expanded="${open}" aria-controls="${idp}cl-body-${c.id}" data-act="ui" data-ui="cl-toggle" data-id="${c.id}" data-pass="${c.pass}" data-k="${idp}cl-${c.id}"${attr(all, "disabled")}>
          <span class="cl-status" aria-hidden="true">${statusIcon}</span>
          <span class="cl-name">${esc(c.name)}</span><span class="sr-only">, ${statusText}</span>
          <span class="cl-method">${esc(c.method)}</span>
          <span class="cl-summary">${esc(open && (c.blocked || (c.pass && !c.check && !c.deviceSelect)) ? "" : c.pass ? c.summary : c.blocked || "")}</span>
          ${all ? "" : `<svg class="ico cl-chev" viewBox="0 0 24 24" aria-hidden="true">${ICON.chevron}</svg>`}
        </button>${body}</li>`;
    }).join("");
    if (inDialog) return `<ol class="cl">${items}</ol>`;
    return `<section class="card checklist" aria-labelledby="cl-title">
      <header class="card__head"><h3 class="card__title" id="cl-title">准备清单</h3><span class="spacer"></span><span class="cl-count tnum${v.passCount === v.checks.length ? " cl-count--done" : ""}">已通过 <span><b>${v.passCount}</b> / ${v.checks.length}</span><span class="cl-meter" aria-hidden="true"><span style="width:${Math.round((v.passCount / v.checks.length) * 100)}%"></span></span></span></header>
      <p class="help">全部通过后自动进入就绪, 不需要额外的"完成"按钮.</p>
      <ol class="cl">${items}</ol>
    </section>`;
  }

  // ===================== 左栏任务卡的公共结构 =====================
  // 批次前检查, 一段四拍, 段验收共用: 顶部标题带 (浅蓝渐变底, 标题 + 状态标签 + 一句说明),
  // 其下按内容分成若干分区, 每个分区以 图标 + 小标题 + 一句说明 开头, 内容与小标题文字左对齐;
  // 主操作固定在卡片底部 (.panel__foot). title / sub / aside / body 均为已转义的 HTML.
  function panelHero({ id, title, tags = "", aside = "", sub = "" }) {
    return `<header class="panel-hero">
      <div class="panel-hero__row"><h3 class="card__title" id="${id}">${title}</h3>${tags}${aside ? `<span class="spacer"></span>${aside}` : ""}</div>
      ${sub ? `<p class="panel-hero__sub">${sub}</p>` : ""}</header>`;
  }
  function section({ ico, title, sub = "", aside = "", body, cls = "" }) {
    return `<section class="sec ${cls}">
      <header class="sec__head${sub ? "" : " sec__head--solo"}"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span>
        <div class="sec__hd"><h4 class="sec__title">${title}</h4>${sub ? `<p class="sec__sub">${sub}</p>` : ""}</div>${aside}</header>
      <div class="sec__body">${body}</div></section>`;
  }
  // 资源图例: 图标 + 名称 + 数值. tone: ok / warn / err, 只改变图标底色与数值颜色.
  function resItem(ico, k, v, { tone = "", sub = "" } = {}) {
    return `<div class="res${tone ? ` is-${tone}` : ""}"><span class="res__ico" aria-hidden="true">${icon(ico)}</span>
      <span class="res__txt"><span class="res__k">${k}</span><span class="res__v tnum">${v}${sub ? `<span class="res__sub">${sub}</span>` : ""}</span></span></div>`;
  }

  // ===================== 批次前检查 =====================
  function renderPrecheck(v) {
    const p = v.precheck;
    const key = v.batch.name;
    if (ui.precheck.key !== key) ui.precheck = { key, task: p.task, target: p.target ? String(p.target) : "" };
    const d = p.disk;
    const lowTone = d.low ? "warn" : "";
    const disk = section({
      ico: "hardDrive", title: "存储空间",
      aside: d.low ? `<span class="tag tag--warn">空间偏低</span>` : "",
      body: `<div class="res-group${d.low ? " is-warn" : ""}">
          ${resItem("cpu", "板端剩余", `<b>${d.board}</b> GB`, { tone: lowTone })}
          ${resItem("laptop", "本机剩余", `<b>${d.local}</b> GB`)}
          ${resItem("film", "约可再录", `<b>${d.segs}</b> 段`, { tone: lowTone })}
        </div>
        ${d.low ? `<div class="sec-alert">${icon("alert", "ico--sm")}<span>空间不足会导致保存不完整. 建议先回传并清理.</span><button type="button" class="btn btn--link" data-act="nav-closed" data-target="数据页">去数据页清理</button></div>` : ""}`,
    });
    // 历史数据: 与存储空间同样以指标卡呈现 (上一批次 | 未回传), 仅作信息展示不做状态着色; 操作放在卡片下方右对齐.
    const o = p.old;
    const old = section({
      ico: "history", title: "历史数据",
      body: `<div class="res-group">
          ${resItem("folder", "上一批次", o ? `<span class="res__name">${esc(o.name)}</span>` : `<span class="muted">—</span>`)}
          ${resItem("cloudUpload", "未回传", `<b>${o ? o.pending : 0}</b> 段`)}
        </div>
        ${o ? `<div class="sec-acts"><button type="button" class="btn btn--link btn--quiet" data-act="cmd" data-cmd="ignore_old" data-k="pc-ignore">忽略</button>
            <button type="button" class="btn btn--soft btn--sm" data-act="nav-closed" data-target="数据页">去回传${icon("chevronRight", "ico--sm")}</button></div>` : ""}`,
    });
    const task = section({
      ico: "clipboard", title: "任务配置",
      body: `<div class="form-row"><label class="form-k" for="pc-task">任务名</label>
          <div class="form-v"><input class="input" id="pc-task" required data-k="pc-task" data-input="pc-task" value="${esc(ui.precheck.task)}"${attr(p.applying, "disabled")}></div></div>
        <div class="form-row"><label class="form-k" for="pc-target">目标段数</label>
          <div class="form-v form-v--inline"><input class="input input--num tnum" id="pc-target" type="number" min="0" placeholder="可选" data-k="pc-target" data-input="pc-target" value="${esc(ui.precheck.target)}"${attr(p.applying, "disabled")}></div></div>`,
    });
    return `<section class="card panel panel--precheck" aria-labelledby="pc-title">
      ${panelHero({ id: "pc-title", title: "批次前检查", tags: `<span class="tag tag--warn">草稿</span>` })}
      ${disk}${old}${task}
      <div class="panel__foot">
        <button type="button" class="btn btn--primary btn--xl btn--center${p.applying ? " is-busy" : ""}" data-act="ui" data-ui="batch-start" data-k="pc-start"${attr(p.applying, "disabled")}><span class="btn__label">${p.applying ? spin : `<svg class="ico ico--fill" viewBox="0 0 24 24" aria-hidden="true">${ICON.play}</svg>`}${p.applying ? "处理中…" : "开始本批次"}</span></button>
        ${p.applying ? `<p class="applying">${esc(p.applying)}</p>` : ""}
      </div>
    </section>`;
  }

  // ===================== 一段四拍 =====================
  function primaryButton(p, extraCls = "") {
    if (!p) return "";
    const keys = (p.keys || []).map((k) => `<kbd>${esc(k.dev)} ${esc(k.key)}</kbd>`).join("");
    const busy = p.processing;
    return `<button type="button" class="btn btn--primary btn--xl${busy ? " is-busy" : ""} ${extraCls}" ${p.cmd ? `data-act="cmd" data-cmd="${p.cmd}"` : ""} data-k="primary"${attr(!p.enabled || busy, "disabled")}${attr(!p.enabled && p.reason, "aria-describedby", "primary-reason")}>
      <span class="btn__label">${busy ? spin : ""}${esc(p.label)}</span>${keys ? `<span class="keys">${keys}</span>` : ""}</button>
      ${p.reason ? `<p class="reason" id="primary-reason">${icon("info", "ico--sm")}${esc(p.reason)}</p>` : ""}`;
  }
  function menuItem(cmd, title, sub, g) {
    const disabled = g && g.hard;
    return `<button type="button" class="menu__item" role="menuitem" data-act="cmd" data-cmd="${cmd}" data-k="more-${cmd}"${attr(disabled, "disabled")}>
      <b>${esc(title)}</b><span>${esc(disabled ? g.hard : sub)}</span></button>`;
  }
  function renderBeats(v) {
    const bt = v.beats;
    const capturing = v.mode === "capturing" || v.mode === "saving";
    const seg = v.seg;
    const segTags = seg
      ? `<span class="tag">第 ${seg.seq} 段</span>${seg.trial ? `<span class="tag tag--primary" title="每个批次的第一段默认为试采">试采</span>` : ""}`
      : v.batch ? `<span class="tag">第 ${v.batch.total + 1} 段</span>${v.batch.total === 0 ? `<span class="tag tag--primary">试采</span>` : ""}` : "";
    const hero = panelHero({ id: "beats-title", title: "一段四拍", aside: segTags, sub: "开录 → 跟随 → 复原 → 保存. 可在页面, 键盘或穿戴者设备上推进." });

    // 录制: 计时与录制编号以资源图例展示, 右上角为录制状态.
    const live = capturing && seg && seg.sessionId;
    const recTag = v.recUnknown ? `<span class="tag tag--warn">状态未知</span>`
      : v.mode === "saving" ? `<span class="tag tag--primary">${spin}保存中</span>`
      : live ? `<span class="tag tag--rec"><i class="rec-dot" aria-hidden="true"></i>录制中</span>`
      : `<span class="tag">待录制</span>`;
    const rec = section({
      ico: "timer", title: "录制", sub: "本段的录制时长与编号", aside: recTag, cls: v.recUnknown ? "is-stale" : "",
      body: `<div class="res-group res-group--rec">
          ${resItem("timer", "录制时长", live ? `<b data-live="rec-elapsed">00:00</b>` : `<b>—</b>`, { tone: live && !v.recUnknown ? "rec" : "" })}
          ${resItem("hash", "录制编号", seg && seg.sessionId ? `<span class="res__code">${esc(seg.sessionId)}</span>` : `<span class="muted">开录后生成</span>`)}
        </div>
        ${v.recUnknown ? `<div class="sec-alert">${icon("alert", "ico--sm")}<span>板端可能仍在录制</span></div>` : ""}`,
    });

    const steps = section({
      ico: "steps", title: "四拍进度", sub: "当前拍以蓝色标出",
      body: `<ol class="beats${v.recUnknown ? " is-gray" : ""}" aria-label="四拍进度">${bt.steps.map((st) => `<li class="beat beat--${st.state}"${attr(st.state === "active" || st.state === "processing", "aria-current", "step")}>
      <span class="beat__dot" aria-hidden="true">${st.state === "done" ? icon("check", "ico--sm") : st.state === "processing" ? spin : st.state === "active" ? "" : st.n}</span>
      <span class="beat__label">${esc(st.label)}</span><span class="beat__meta">${esc(st.meta || (st.state === "next" ? "下一步" : ""))}</span></li>`).join("")}</ol>`,
    });

    const note = bt.note ? `<p class="panel-note${v.recUnknown || /恢复/.test(bt.note) ? " is-warn" : ""}">${icon("info", "ico--sm")}<span>${esc(bt.note)}</span></p>` : "";
    let next;
    if (v.resultUnknown) {
      next = `<div class="unknown-card" role="alert"><h4>${icon("alert")}结果未知</h4>
        <p>未能确认是否已开始录制 (45 秒无结果). 在状态确认前, 请不要让穿戴者开始动作.</p>
        <button type="button" class="btn btn--primary btn--block" data-act="cmd" data-cmd="refresh_status" data-k="refresh">刷新状态</button>
        <p class="help">不提供重试开录. 仍不确定时查看诊断.</p></div>`;
    } else {
      next = `<div class="next">${primaryButton(bt.primary)}
        ${bt.alt ? `<p class="alt-action">或 <button type="button" class="btn btn--link" data-act="cmd" data-cmd="${bt.alt.cmd}" data-k="alt"${attr(!bt.alt.enabled, "disabled")}>${esc(bt.alt.label)}</button> <span class="muted">(${bt.alt.keys.map((k) => `${esc(k.dev)} ${esc(k.key)}`).join(" / ")})</span></p>` : ""}</div>`;
    }
    const m = v.more;
    const more = `<div class="menu">
      <button type="button" class="btn btn--secondary" aria-haspopup="menu" aria-expanded="${ui.menu === "more"}" data-act="ui" data-ui="menu" data-menu="more" data-k="more">更多 ${icon("chevron", "ico--sm")}</button>
      ${ui.menu === "more" ? `<div class="menu__pop" role="menu" aria-label="更多操作">
        ${menuItem("wrap_up", "一键收尾", "复原 → 等过渡结束 → 停止并保存. 不等于停机, 紧急情况请用板端手柄", m.wrap_up)}
        ${menuItem("recalibrate", m.recalibLabel, "重新标定后需重新核对预览. 该段 (如在录) 通常不合格", m.recalibrate)}
        ${menuItem("change_wearer", "更换穿戴者", "更换后需重新标定并核对预览", m.change_wearer)}
        ${menuItem("stop_only", "仅停止录制", "不复原, 需确认", m.stop_only)}
      </div>` : ""}</div>`;
    const mark = `<div class="menu">
      <button type="button" class="btn btn--secondary" aria-haspopup="true" aria-expanded="${ui.menu === "mark"}" data-act="ui" data-ui="menu" data-menu="mark" data-k="mark"${attr(!v.markEnabled, "disabled")} title="${v.markEnabled ? "标记录制内当前时刻的异常" : "仅在录制中可标记"}">${icon("flag", "ico--sm")}标记异常</button>
      ${ui.menu === "mark" ? `<div class="menu__pop" role="dialog" aria-label="标记异常"><p class="menu__head">选择标签, 自动带上录制内时刻</p>
        <div class="chips">${v.markTags.map((t) => `<button type="button" class="chip" data-act="mark" data-tag="${esc(t)}" data-k="mark-${esc(t)}">${esc(t)}</button>`).join("")}</div></div>` : ""}</div>`;
    // 下一步 (主操作) 与辅助操作固定在卡片底部, 与批次前检查的"开始本批次"同一位置.
    return `<section class="card panel" aria-labelledby="beats-title">${hero}${rec}${steps}
      <div class="panel__foot"><p class="panel__foot-k">${icon("next", "ico--sm")}下一步</p>${note}${next}<div class="panel-actions">${more}${mark}</div></div></section>`;
  }

  // ===================== 段验收卡 =====================
  function renderReview(v) {
    const r = v.review;
    if (ui.review.key !== r.sessionId) ui.review = { key: r.sessionId, completion: null, wearer: r.wearerDefault, tags: [], note: "" };
    const f = ui.review;
    const err = r.error;
    const canConfirm = !!f.completion;
    const confirmBtn = `<button type="button" class="btn ${err ? "btn--secondary" : "btn--primary"} btn--block" data-act="review" data-cmd="accept" data-k="rv-accept"${attr(!canConfirm, "disabled")}${attr(!canConfirm, "aria-describedby", "rv-reason")}>确认, 准备下一段</button>`;
    const deferBtn = `<button type="button" class="btn btn--secondary btn--block" data-act="review" data-cmd="defer" data-k="rv-defer">稍后补记</button>`;
    const redoBtn = `<button type="button" class="btn ${err ? "btn--primary" : "btn--danger"} btn--block" data-act="review" data-cmd="redo" data-k="rv-redo">标记需重采</button>`;
    // 自动核对: 时长 / 结果 / 完整性 / 缺失话题 为 2 × 2 图例, 通过为绿, 异常为红; 其余只读信息列在下方.
    const tone = (cond) => (cond ? "ok" : "err");
    const missing = r.missingTopics.length;
    const auto = section({
      ico: "shield", title: "自动核对", sub: "机器能算的已自动带出",
      aside: err ? `<span class="tag tag--err">有异常</span>` : `<span class="tag tag--ok">${icon("check", "ico--sm")}通过</span>`,
      body: `<div class="res-grid">
          ${resItem("timer", "时长", `<b>${esc(r.durationText)}</b>`)}
          ${resItem("save", "结果", r.result === "saved" ? "已保存" : "不完整", { tone: tone(r.result === "saved"), sub: r.result === "saved" ? "saved" : "incomplete" })}
          ${resItem("database", "完整性", r.countsFinal ? "正常" : "未完成", { tone: tone(r.countsFinal) })}
          ${resItem("radio", "缺失话题", missing ? `${missing} 个` : "无", { tone: tone(!missing) })}
        </div>
        <dl class="kv">
          <dt>录制编号</dt><dd><span class="res__code">${esc(r.sessionId)}</span><button type="button" class="rv-copy" data-act="copy" data-text="${esc(r.sessionId)}" aria-label="复制录制编号" title="复制录制编号">${icon("copy", "ico--sm")}</button></dd>
          ${missing ? `<dt>缺失话题</dt><dd class="is-err">${esc(r.missingTopics.join(", "))}</dd>` : ""}
          <dt>输入设备</dt><dd>${esc(r.device)}</dd>
          <dt>批次 / 任务</dt><dd>${esc(r.batch)} · ${esc(r.task)}</dd>
        </dl>`,
    });
    const manual = section({
      ico: "clipboard", title: "人工补充", sub: "只需补充下面两三项",
      body: `<fieldset class="rv-field"><legend><span class="req" aria-hidden="true">*</span>任务完成情况</legend>
          <div class="rv-radios" role="radiogroup" aria-label="任务完成情况">${["成功", "失败", "中断"].map((c) => `<button type="button" class="chip" role="radio" aria-checked="${f.completion === c}" data-act="rv-completion" data-value="${c}" data-k="rv-c-${c}">${c}</button>`).join("")}</div></fieldset>
        <div class="rv-field"><label class="rv-label" for="rv-wearer">穿戴者 <span class="muted">(默认上一次)</span></label>
          <select class="input" id="rv-wearer" data-input="rv-wearer" data-k="rv-wearer">${r.wearers.map((w) => `<option${attr(w === f.wearer, "selected")}>${esc(w)}</option>`).join("")}</select></div>
        <div class="rv-field"><span class="rv-label">备注 <span class="muted">(可选)</span></span>
          ${r.marks.length ? `<ul class="rv-marks">${r.marks.map((m) => `<li>${icon("flag", "ico--sm")}<span class="t">录制内 ${esc(m.at)}</span><b>${esc(m.tag)}</b><span class="muted">录制中标记</span></li>`).join("")}</ul>` : ""}
          <div class="chips" role="group" aria-label="常用标签">${v.markTags.map((t) => `<button type="button" class="chip" aria-pressed="${f.tags.includes(t)}" data-act="rv-tag" data-value="${esc(t)}" data-k="rv-t-${esc(t)}">${esc(t)}</button>`).join("")}</div>
          <textarea class="input" aria-label="备注" placeholder="补充说明 (可选)" data-input="rv-note" data-k="rv-note">${esc(f.note)}</textarea></div>`,
    });
    return `<section class="card panel review${err ? " review--error" : ""}" aria-labelledby="rv-title">
      ${panelHero({ id: "rv-title", title: "段验收", aside: `<span class="tag">第 ${r.seq} 段</span>${r.trial ? `<span class="tag tag--primary">试采</span>` : ""}` })}
      ${err ? `<div class="rv-state rv-state--error" role="alert"><span class="rv-state__ico">${icon("error")}</span><div><p><b>${esc(err.title)}</b> ${esc(err.reason)}</p><p class="help">${esc(err.advice)}</p></div></div>`
        : `<div class="rv-state"><span class="rv-state__ico">${icon("check")}</span><div><p><b>已保存</b> 自动核对通过</p><p class="help">选择任务完成情况后即可确认, 准备下一段.</p></div></div>`}
      ${r.trial && !err ? `<div class="rv-trial">${icon("info", "ico--sm")}<span>首段试采: 建议先回传并回放首段, 再继续正式采集. <button type="button" class="btn btn--link" style="font-size:12px" data-act="nav-closed" data-target="数据页的质检工作区">去质检</button> (非强制)</span></div>` : ""}
      ${auto}${manual}
      <div class="panel__foot rv-actions">
        ${err ? redoBtn : confirmBtn}
        ${!canConfirm && !err ? `<p class="reason" id="rv-reason" style="margin:0">${icon("info", "ico--sm")}请选择任务完成情况</p>` : ""}
        <div class="rv-actions__row">${err ? confirmBtn : deferBtn}${err ? deferBtn : redoBtn}</div>
        ${err && !canConfirm ? `<p class="reason" id="rv-reason" style="margin:0">${icon("info", "ico--sm")}确认前请选择任务完成情况</p>` : ""}
      </div>
    </section>`;
  }

  // ===================== 最近操作 =====================
  const LOG_LEVEL = { info: "信息", ok: "成功", warn: "警告", error: "错误" };
  function renderLog(v) {
    const count = (lv) => v.log.filter((e) => e.level === lv).length;
    const nWarn = count("warn"), nErr = count("error"), nAttn = nWarn + nErr;
    const filter = ui.logFilter === "attn" ? "attn" : "all";
    const rows = filter === "attn" ? v.log.filter((e) => e.level === "warn" || e.level === "error") : v.log;
    const chip = (key, label) => `<button type="button" class="chip" aria-pressed="${filter === key}" data-act="ui" data-ui="log-filter" data-filter="${key}" data-k="lg-${key}">${label}</button>`;
    const list = rows.length
      ? rows.map((e) => `<li class="lg-row lg-row--${esc(e.level)}"><time class="lg-t">${esc(e.time)}</time><span class="lg-lv">${LOG_LEVEL[e.level] || LOG_LEVEL.info}</span><span class="lg-who">${esc(e.who)}</span><span class="lg-text">${esc(e.text)}</span></li>`).join("")
      : `<li class="lg-empty">${v.log.length ? "没有警告或错误" : "暂无操作"}</li>`;
    return `<header class="lg-head">
        <h3 class="lg-title" id="lg-title">最近操作</h3>
        <span class="lg-sum tnum">共 ${v.log.length} 条${nErr ? `<span class="lg-sum__n lg-sum__n--error">${nErr} 错误</span>` : ""}${nWarn ? `<span class="lg-sum__n lg-sum__n--warn">${nWarn} 警告</span>` : ""}</span>
        <div class="lg-filter" role="group" aria-label="筛选">${chip("all", "全部")}${chip("attn", `警告与错误${nAttn ? ` ${nAttn}` : ""}`)}</div>
      </header>
      <ol class="lg-list" role="log" aria-labelledby="lg-title" tabindex="0">${list}</ol>`;
  }

  // ===================== 对话框与全屏引导 =====================
  function renderConfirm(d) {
    return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-text">
      <h3 class="modal__title" id="dlg-title">${esc(d.title || "请确认")}</h3>
      <p class="modal__text" id="dlg-text">${esc(d.text)}</p>
      <div class="modal__foot"><button type="button" class="btn btn--secondary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel" data-autofocus>取消</button>
      <button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-ok" data-k="dlg-ok">${esc(d.confirmLabel || "确认")}</button></div></div></div>`;
  }
  function renderRecheck(v) {
    return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal modal--wide" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
      <h3 class="modal__title" id="dlg-title">就绪检查 · 复查</h3>
      <p class="help" style="margin-bottom:12px">每段开录前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿. 人工项不需要重做.</p>
      ${renderChecklist(v, { all: true, inDialog: true })}
      <div class="modal__foot"><button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-close" data-autofocus>关闭</button></div></div></div>`;
  }
  function renderWearer(v, d) {
    return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
      <h3 class="modal__title" id="dlg-title">更换穿戴者</h3>
      <p class="modal__text">更换穿戴者后需重新${v.demo.device === "pico" ? "在头显内校准" : "标定"}, 并重新核对预览.</p>
      <label class="rv-label" for="dlg-wearer" style="display:block;margin-bottom:6px;font-size:12px;color:var(--rp-text-secondary)">新的穿戴者</label>
      <select class="input" id="dlg-wearer" data-input="dlg-wearer" data-k="dlg-wearer" data-autofocus>${v.wearers.map((w) => `<option${attr(w === d.value, "selected")}>${esc(w)}</option>`).join("")}</select>
      <div class="modal__foot"><button type="button" class="btn btn--secondary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel">取消</button>
      <button type="button" class="btn btn--primary" data-act="ui" data-ui="wearer-ok" data-k="dlg-ok"${attr(d.value === v.lastWearer, "disabled")}>更换</button></div></div></div>`;
  }
  function renderWizard(v) {
    const w = v.wizard;
    const st = (i) => {
      const done = [w.step1.pass, w.robotSupported, w.exited, w.boardClosed, false][i - 1];
      const unlocked = [true, w.step1.pass, w.step1.pass && w.robotSupported, w.exited, w.exited && w.boardClosed][i - 1];
      return { done, unlocked, cls: done ? "is-done" : unlocked ? "is-current" : "is-locked" };
    };
    const dot = (i, s) => `<span class="beat__dot" aria-hidden="true">${s.done ? icon("check", "ico--sm") : i}</span>`;
    const s1 = st(1), s2 = st(2), s3 = st(3), s4 = st(4), s5 = st(5);
    const sm = w.summary;
    return `<div class="modal-backdrop"><div class="modal modal--wide" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
      <h3 class="modal__title" id="dlg-title">结束批次 ${esc(sm.batch)}</h3>
      <p class="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
      <ol class="wz">
        <li class="wz-step ${s1.cls}">${dot(1, s1)}<div><h4>核对录制 <span class="tag">自动</span></h4><p>${esc(w.step1.text)}</p>
          ${w.step1.wrapUp ? `<button type="button" class="btn btn--primary btn--sm" data-act="cmd" data-cmd="wrap_up" data-k="wz-wrap">一键收尾</button>` : ""}</div></li>
        <li class="wz-step ${s2.cls}">${dot(2, s2)}<div><h4>支撑机器人并失能 <span class="tag">人工</span></h4>
          <label class="check"><input type="checkbox" data-act="wizard" data-field="robotSupported" data-k="wz-2"${attr(w.robotSupported, "checked")}${attr(!s2.unlocked || w.exited, "disabled")}>已按实机流程支撑机器人, 并用板端手柄停止推理, 失能</label></div></li>
        <li class="wz-step ${s3.cls}">${dot(3, s3)}<div><h4>退出遥操 <span class="tag">自动执行</span></h4>
          <p class="help" style="margin-bottom:8px">退出遥操不会停止板端录制. 前置核对已保证没有进行中的录制.</p>
          ${w.exited ? `<p style="color:var(--rp-ok);margin:0">已退出遥操</p>` : `<button type="button" class="btn btn--primary btn--sm${w.exiting ? " is-busy" : ""}" data-act="cmd" data-cmd="exit_teleop" data-k="wz-exit"${attr(!s3.unlocked || w.exiting, "disabled")}>${w.exiting ? spin + "退出中…" : "退出遥操"}</button>`}</div></li>
        <li class="wz-step ${s4.cls}">${dot(4, s4)}<div><h4>板端关闭采集服务 <span class="tag">人工</span></h4>
          <label class="check"><input type="checkbox" data-act="wizard" data-field="boardClosed" data-k="wz-4"${attr(w.boardClosed, "checked")}${attr(!s4.unlocked, "disabled")}>板端已关闭遥操并退出采集服务</label></div></li>
        <li class="wz-step ${s5.cls}">${dot(5, s5)}<div><h4>本批次摘要</h4>
          ${s5.unlocked ? `<dl class="wz-sum">
            <div><dt>段数</dt><dd>${sm.segments}</dd></div><div><dt>成功 / 失败 / 中断</dt><dd>${sm.success} / ${sm.failed} / ${sm.interrupted}</dd></div><div><dt>待回传</dt><dd>${sm.upload}</dd></div>
            <div><dt>待补记</dt><dd>${sm.deferred}</dd></div><div><dt>待重采</dt><dd>${sm.redo}</dd></div></dl>
            <button type="button" class="btn btn--primary" data-act="ui" data-ui="wizard-finish" data-k="wz-go">去回传本批次</button>` : `<p class="help">完成前面各步后显示.</p>`}</div></li>
      </ol>
      <div class="modal__foot">${w.exited ? `<button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-close">完成, 留在采集页</button>` : `<button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-cancel" data-autofocus>取消</button>`}</div>
    </div></div>`;
  }
  const POSE_IMG = (name) => `../../../../../rp_teleop/docs/assets/pnlink_sop/${name}.webp`;
  function poseFigure(name, title, caption) {
    return `<figure class="calib__pose"><img src="${POSE_IMG(name)}" alt="${esc(title)} 示意" onerror="this.style.visibility='hidden'"><figcaption>${esc(caption)}</figcaption></figure>`;
  }
  function renderCalib(v) {
    const c = v.calib;
    const names = ["就位", "倒计时", "采集", "等待结果", "完成"];
    const steps = names.map((n, i) => {
      const k = i + 1;
      const cls = k < c.stage || (k === 5 && c.stage === 5 && !c.failed) ? "is-done" : k === c.stage ? "is-current" : "";
      return `<li class="${cls}"${attr(k === c.stage, "aria-current", "step")}>${"①②③④⑤"[i]} ${n}</li>`;
    }).join("");
    let body = "";
    if (c.stage === 1) {
      body = `<div class="calib__panel"><h3>就位</h3><p>传感器和手套已固定, 站到标定位置. 页面已先让目标复原 (标定只在复原状态接受).</p>
        <label class="check" style="margin-bottom:20px"><input type="checkbox" data-act="calib-ready" data-k="cal-ready"${attr(c.ready, "checked")} data-autofocus>传感器和手套已固定, 已站到标定位置</label>
        <div><button type="button" class="btn btn--primary" data-act="cmd" data-cmd="calib_start" data-k="cal-start"${attr(!c.ready, "disabled")}>开始</button></div></div>
        ${poseFigure("v_pose", "V-Pose", "接下来先摆 V-Pose: 双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°")}`;
    } else if (c.stage === 2) {
      body = `<div class="calib__panel" aria-live="polite"><span class="calib__pose-name">V-Pose</span><div class="calib__count">${c.countdown}</div>
        <h3>摆好 V-Pose, 保持稳定</h3><p>倒计时结束后出现进度, 再开始转向 B-Pose. 不要提前.</p></div>
        ${poseFigure("v_pose", "V-Pose", "双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°")}`;
    } else if (c.stage === 3) {
      const C = 2 * Math.PI * 68;
      body = `<div class="calib__panel"><span class="calib__pose-name">B-Pose</span>
        <svg class="ring" viewBox="0 0 160 160" role="progressbar" aria-label="采集进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${c.progress}"><circle class="bg" cx="80" cy="80" r="68"/><circle class="fg" cx="80" cy="80" r="68" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - c.progress / 100)}"/><text x="80" y="92" text-anchor="middle">${c.progress}%</text></svg>
        <h3>缓慢, 连续地转到 B-Pose</h3><p>保持双手并拢, 拇指与四指约 45°. 不要提前完成.</p></div>
        ${poseFigure("b_pose", "B-Pose", "保持双手并拢, 拇指与四指约 45°, 到达图中姿势")}`;
    } else if (c.stage === 4) {
      body = `<div class="calib__panel" role="status"><div class="calib__result" style="color:var(--rp-primary)">${spin}<h3 style="margin:0">请保持不动, 等待设备结果</h3></div><p style="margin-top:12px">进度已到 100%, 设备返回最终结果前不代表成功.</p></div>`;
    } else if (c.failed) {
      body = `<div class="calib__panel" role="alert"><div class="calib__result calib__result--err">${icon("error", "ico--lg")}<h3 style="margin:0">标定失败</h3></div>
        <p style="margin-top:12px">${esc(c.failed)}</p><div class="cl-actions"><button type="button" class="btn btn--primary" data-act="cmd" data-cmd="calib_retry" data-k="cal-retry" data-autofocus>重试</button></div></div>`;
    } else {
      body = `<div class="calib__panel" role="status"><div class="calib__result calib__result--ok">${icon("check", "ico--lg")}<h3 style="margin:0">标定完成</h3></div><p style="margin-top:12px">即将回到准备清单, 请核对预览.</p></div>`;
    }
    return `<div class="calib" role="dialog" aria-modal="true" aria-labelledby="cal-title">
      <header class="calib__head"><h2 class="calib__title" id="cal-title">PN-Link 标定</h2><ol class="calib__steps" aria-label="标定步骤">${steps}</ol></header>
      <div class="calib__body">${body}</div>
      <footer class="calib__foot"><span class="help">设备要求其他动作 (T-Pose, A-Pose 等) 时, 以设备返回的动作名为准. 标定成功后不要提前跟随.</span>
        <button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="calib_close" data-k="cal-close">${c.stage === 5 && !c.failed ? "返回准备清单" : "取消标定"}</button></footer>
    </div>`;
  }
  function renderOverlay(v) {
    if (v.calib) return renderCalib(v);
    if (v.wizard) return renderWizard(v);
    const d = ui.dialog;
    if (!d) return "";
    if (d.type === "confirm") return renderConfirm(d);
    if (d.type === "recheck") return renderRecheck(v);
    if (d.type === "wearer") return renderWearer(v, d);
    return "";
  }

  // ===================== 展开预览 =====================
  // 侧栏预览右上角的展开按钮打开 (画面可拖动, 点击画面不展开). 用户选择展开, 就是要放大查看并专注于预览:
  // 预览窗居中, 页面其余部分压暗并不可操作 (模态), 焦点留在窗内. 尺寸由 CSS 按视口取能放下的最大 16:9 画面.
  // 外框 (遮罩 + 窗口) 只创建一次, 每次渲染只替换窗口内容, 画面保持实时.
  function floatHost() { return $("#cp-float"); }
  function renderFloat(v) {
    const p = v.preview;
    const links = v.telemetry.map((t) => `<span class="link-pill link-pill--${t.state}"><span class="sb-dot" aria-hidden="true"></span><b>${esc(t.name)}</b> <span class="tnum" data-live="tele-${t.ch}">—</span></span>`).join("");
    return `<header class="pf-head">
        <h3 class="pf-title" id="pf-title">实时预览 <span class="tag">只读</span></h3>${p.device ? `<span class="tag">${esc(p.device)}</span>` : ""}
        <span class="spacer"></span>
        <button type="button" class="icon-btn" data-act="ui" data-ui="float-close" data-k="pf-close" aria-label="收起预览 (Esc)" title="收起预览 (Esc)">${icon("close")}</button>
      </header>
      <div class="pv ${previewClasses(p).join(" ")}">
        <div class="pv-stage pf-stage">${previewStageInner(p)}</div>
      </div>
      <footer class="pf-foot">
        <p class="pv-note">${icon("info", "ico--sm")}显示的是目标, 不是机器人实际姿态</p>
        <div class="pf-links">${links}</div>
      </footer>`;
  }
  let floatReturn = null;
  function openFloat(from) {
    floatReturn = from || null;
    ui.float = true;
    render();
    floatHost().querySelector('[data-k="pf-close"]')?.focus({ preventScroll: true });
  }
  function closeFloat() {
    if (!ui.float) return;
    ui.float = false;
    render();
    const back = floatReturn && document.contains(floatReturn) ? floatReturn : $('[data-k="pv-float"]');
    floatReturn = null;
    back?.focus({ preventScroll: true });
  }
  function syncFloat(v) {
    const host = floatHost();
    document.documentElement.classList.toggle("is-pf-open", ui.float); // 打开期间页面不滚动
    if (!ui.float) {
      const win = host.querySelector(".pf");
      if (win) { prev.delete(win); host.innerHTML = ""; }
      return;
    }
    let win = host.querySelector(".pf");
    const fresh = !win;
    if (fresh) {
      host.innerHTML = `<div class="pf-backdrop pf--enter" data-act="ui" data-ui="float-close" data-self="1"><section class="pf" role="dialog" aria-modal="true" aria-labelledby="pf-title"></section></div>`;
      win = host.querySelector(".pf");
    }
    patch(win, renderFloat(v));
    if (fresh) { const bd = host.firstElementChild; void bd.offsetWidth; bd.classList.remove("pf--enter"); } // 强制重排后移除, 触发展开过渡
  }

  // ===================== 最近操作: 只露出最新 3 条 =====================
  // 列表区高度 = 前 3 条的实际高度 (描述换行时也刚好露出 3 条), 其余在列表内上下滑动查看.
  // 下方还有记录时列表底部渐隐, 提示可以继续滑动.
  const LOG_VISIBLE = 3;
  function syncLog() {
    const list = $("#cp-log .lg-list");
    if (!list) return;
    const rows = [...list.children].slice(0, LOG_VISIBLE);
    const h = rows.reduce((sum, r) => sum + r.offsetHeight, 0);
    const want = h ? `${h}px` : "";
    if (list.style.maxHeight !== want) list.style.maxHeight = want;
    syncLogFade(list);
  }
  function syncLogFade(list) {
    const more = list.scrollHeight - list.clientHeight - list.scrollTop > 1;
    list.classList.toggle("is-more", more);
    list.classList.toggle("is-scrolled", list.scrollTop > 1);
  }

  // ===================== 整页 =====================
  function render() {
    view = B.view();
    const v = view;

    // 就绪后自动建草稿批次: 提示一次.
    const bs = v.batch ? v.batch.state : null;
    if (bs === "draft" && ui.lastBatchState === null && ui.lastMode !== null) toast(`已就绪. 已自动创建批次 ${v.batch.name}`);
    ui.lastBatchState = bs;
    if (ui.lastMode !== v.mode) {
      if (v.mode !== "capturing" && v.mode !== "ready") ui.menu = null;
      if (v.mode === "not_ready") ui.cl = null; // 回到准备清单时重新展开第一个未完成项
      ui.lastMode = v.mode;
    }

    patch($("#cp-statusbar"), renderStatusbar(v));
    patch($("#cp-banners"), renderBanners(v));
    patch($("#cp-batchbar"), renderBatchbar(v));

    // 布局一致: 所有模式都是"任务卡在左 (固定宽度), 实时预览在右 (占满其余宽度)", 换模式只替换左栏卡片.
    // 左栏依次为 准备清单 → 批次前检查 → 一段四拍 ⇄ 段验收. 待核对预览时只突出右侧预览 (pv--verify).
    let main;
    if (v.mode === "not_ready") main = renderChecklist(v);
    else if (v.mode === "review") main = renderReview(v);
    else if (v.precheck) main = renderPrecheck(v);
    else main = renderBeats(v);
    patch($("#cp-main"), main);
    patch($("#cp-side"), renderPreview(v, { verify: v.focusPreview, fullscreen: v.mode === "capturing" || v.mode === "saving" }));
    const logList = $("#cp-log .lg-list");
    const logTop = logList ? logList.scrollTop : 0;
    if (patch($("#cp-log"), renderLog(v)) && logTop) $("#cp-log .lg-list").scrollTop = logTop; // 新记录在顶部, 滚动中的阅读位置保留
    syncLog();
    syncFloat(v);

    const overlay = $("#cp-overlay");
    const hadModal = !!overlay.querySelector(".modal-backdrop");
    if (patch(overlay, renderOverlay(v))) {
      // 对话框首次出现时播放与展开预览相同的展开过渡; 之后的重渲染 (innerHTML 替换) 不再重播.
      const bd = overlay.querySelector(".modal-backdrop");
      if (bd && !hadModal) { bd.classList.add("modal--enter"); void bd.offsetWidth; bd.classList.remove("modal--enter"); }
      const af = overlay.querySelector("[data-autofocus]:not([disabled])");
      if (af && !overlay.contains(document.activeElement)) af.focus();
    }
    document.documentElement.classList.toggle("is-modal-open", !!overlay.firstElementChild); // 对话框/标定打开期间页面不滚动
    renderDemo(v);
    updateLive();
  }

  // 高频数字: 录制计时, 遥测读数, 中断时长.
  let readings = {};
  let lastReadAt = 0;
  function updateLive() {
    const t = Date.now();
    if (t - lastReadAt >= 200) { readings = B.telemetryReadings(); lastReadAt = t; }
    const el = B.fmt.mmss(B.elapsed());
    document.querySelectorAll('[data-live="rec-elapsed"]').forEach((n) => { if (n.textContent !== el) n.textContent = el; });
    for (const ch of ["body", "left", "right"]) {
      const r = readings[ch];
      const text = !r || (r.hz == null && r.age == null) ? "—" : r.hz == null ? `超时 · ${r.age} ms` : `${r.hz.toFixed(1)} Hz · ${r.age} ms`;
      document.querySelectorAll(`[data-live="tele-${ch}"]`).forEach((n) => { n.textContent = text; });
    }
    const fault = readings.body && readings.body.hz == null && readings.body.age != null ? readings.body : ["left", "right"].map((c) => readings[c]).find((r) => r && r.hz == null && r.age != null);
    document.querySelectorAll('[data-live="fault-age"]').forEach((n) => { n.textContent = fault ? `${fault.age} ms` : "—"; });
  }

  // ===================== 交互 =====================
  function toast(text, tone) {
    const host = $("#cp-toasts");
    const el = document.createElement("div");
    el.className = `toast${tone === "warn" ? " toast--warn" : ""}`;
    el.textContent = text;
    host.append(el);
    setTimeout(() => el.remove(), 3600);
  }

  // 发送命令: 硬限制提示原因, 软限制弹一次确认后带确认重发 (5.8 软限制的确认流程).
  async function run(cmd, args = {}) {
    const res = await B.command(cmd, args);
    if (res.error) toast(res.error, "warn");
    else if (res.confirm) {
      ui.dialog = {
        type: "confirm", title: "请确认", text: res.confirm.text, confirmLabel: res.confirm.confirmLabel,
        onOk: () => run(cmd, { ...args, confirmed: true }),
        returnFocus: document.activeElement,
      };
      render();
    }
    return res;
  }

  function closeDialog() {
    const d = ui.dialog;
    ui.dialog = null;
    render();
    if (d && d.returnFocus && document.contains(d.returnFocus)) d.returnFocus.focus();
  }

  const nav = (target) => toast(`原型仅包含采集页, 未跳转到${target}.`);

  function onClick(ev) {
    const el = ev.target.closest("[data-act]");
    // 点击菜单外部时收起菜单.
    if (ui.menu && !ev.target.closest(".menu")) { ui.menu = null; render(); }
    if (!el || el.disabled) return;
    if (el.dataset.self && ev.target !== el) return; // 对话框背景: 只响应点在背景本身
    const act = el.dataset.act;
    switch (act) {
      case "cmd": {
        const cmd = el.dataset.cmd;
        ui.menu = null;
        if (cmd === "change_wearer") {
          const g = view.more.change_wearer;
          if (g && g.hard) return toast(g.hard, "warn");
          ui.dialog = { type: "wearer", value: view.lastWearer, returnFocus: el };
          return render();
        }
        if (el.dataset.confirm) {
          ui.dialog = { type: "confirm", title: "停止并保存这段录制?", text: "页面将接管这段录制并发送停止请求, 再等待最终保存结果. 该段通常缺少复原, 保存后请在数据页补记.", confirmLabel: "停止并保存", onOk: () => run(cmd), returnFocus: el };
          return render();
        }
        run(cmd).then((res) => {
          if (cmd === "wizard_close" && res.finished) toast("批次已结束. 页面回到准备清单.");
        });
        return render();
      }
      case "ui": return onUi(el);
      case "nav-closed": return nav(el.dataset.target);
      case "device": return run("select_device", { device: el.dataset.device });
      case "mark":
        ui.menu = null;
        B.command("mark", { tag: el.dataset.tag }).then((r) => { if (r.ok) toast(`已标记 ${el.dataset.tag} · 录制内 ${r.at}`); else if (r.error) toast(r.error, "warn"); });
        return render();
      case "rv-completion": ui.review.completion = el.dataset.value; return render();
      case "rv-tag": {
        const t = el.dataset.value;
        const tags = ui.review.tags;
        ui.review.tags = tags.includes(t) ? tags.filter((x) => x !== t) : [...tags, t];
        return render();
      }
      case "review": {
        const f = ui.review;
        const note = [f.tags.join(", "), f.note.trim()].filter(Boolean).join("; ");
        run(el.dataset.cmd, { completion: f.completion, wearer: f.wearer, tags: f.tags, note }).then((r) => {
          if (r.ok) toast({ accept: "已确认, 准备下一段", defer: "已计入待补记, 可在数据页补填", redo: "已标记需重采, 批次条待重采 +1" }[el.dataset.cmd]);
        });
        return;
      }
      case "copy":
        navigator.clipboard?.writeText(el.dataset.text).then(() => toast("已复制录制编号"), () => toast("复制失败, 请手动选择编号", "warn"));
        return;
      default:
    }
  }

  function onUi(el) {
    switch (el.dataset.ui) {
      case "cl-toggle": {
        const id = el.dataset.id;
        const c = view.checks.find((x) => x.id === id);
        const first = firstPending(view);
        ui.cl = openId(view) === id ? { id: null, first: first && first.id } : { id, pass: c.pass };
        return render();
      }
      case "log-filter": ui.logFilter = el.dataset.filter; return render();
      case "menu": ui.menu = ui.menu === el.dataset.menu ? null : el.dataset.menu; return render();
      case "recheck":
        if (view.mode === "not_ready") { $("#cl-title")?.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
        ui.dialog = { type: "recheck", returnFocus: el };
        return render();
      case "dialog-cancel": return closeDialog();
      case "dialog-ok": { const d = ui.dialog; closeDialog(); d.onOk && d.onOk(); return; }
      case "wearer-ok": {
        const d = ui.dialog;
        closeDialog();
        run("change_wearer", { wearer: d.value }).then(() => toast(`已更换穿戴者为 ${d.value}, 请重新标定并核对预览`));
        return;
      }
      case "edit": {
        const f = el.dataset.field;
        ui.edit = { field: f, value: view.batch[f] };
        render();
        const input = document.querySelector(`[data-k="edit-${f}"]`);
        input && (input.focus(), input.select());
        return;
      }
      case "edit-cancel": ui.edit = null; render(); document.querySelector('[data-k="bb-name"]')?.focus(); return;
      case "edit-save": return saveEdit();
      case "batch-start": {
        const p = ui.precheck;
        run("batch_set_target", { target: p.target });
        run("batch_start", { task: p.task }).then((r) => r.ok && toast("本批次已开始, 可以开始录制"));
        return render();
      }
      case "float-open": return openFloat(el.matches("button") ? el : null);
      case "float-close": return closeFloat();
      case "fullscreen": {
        const host = el.closest(".cp-grid__main, .cp-grid__side");
        if (document.fullscreenElement) document.exitFullscreen();
        else host?.requestFullscreen?.();
        return;
      }
      case "wizard-finish":
        nav("数据页 (正式版会跳转并筛选本批次)");
        run("wizard_close").then((r) => r.finished && toast("批次已结束. 页面回到准备清单."));
        return;
      default:
    }
  }

  function saveEdit() {
    const e = ui.edit;
    if (!e) return;
    ui.edit = null;
    if (e.field === "name") run("batch_rename", { name: e.value });
    else run("task_apply", { task: e.value }).then((r) => r.ok && toast("任务名已生效"));
    render();
  }

  function onChange(ev) {
    const el = ev.target;
    const act = el.dataset.act;
    if (act === "check") return run("set_check", { field: el.dataset.field, value: el.checked });
    if (act === "calib-ready") return run("calib_ready", { value: el.checked });
    if (act === "wizard") return run("wizard_set", { field: el.dataset.field, value: el.checked });
    if (el.dataset.input === "rv-wearer") { ui.review.wearer = el.value; return render(); }
    if (el.dataset.input === "dlg-wearer") { ui.dialog.value = el.value; return render(); }
  }
  function onInput(ev) {
    const el = ev.target;
    switch (el.dataset.input) {
      case "edit": ui.edit.value = el.value; break;
      case "pc-task": ui.precheck.task = el.value; break;
      case "pc-target": ui.precheck.target = el.value; break;
      case "rv-note": ui.review.note = el.value; break;
      default:
    }
  }

  // 键盘快捷键沿用电脑端终端键位 (4.4.4 规则 7). 只在页面获得焦点且不在输入框内时生效.
  const SHORTCUTS = { b: "record_start", a: "follow", x: "restore", s: "stop_save", e: "publish_toggle", c: "calib_open" };
  function onKey(ev) {
    if (ev.key === "Escape") {
      if (ui.float) { closeFloat(); return; }
      if (ui.menu) { ui.menu = null; render(); return; }
      if (ui.edit) { ui.edit = null; render(); return; }
      if (ui.dialog) { closeDialog(); return; }
      if (view.calib) { run("calib_close"); return; }
      if (view.wizard && !view.wizard.exited) { run("wizard_close"); return; }
      return;
    }
    if (ui.float) {
      // 展开预览是模态的: 焦点留在窗内 (窗内只有收起按钮), 页面快捷键暂停.
      if (ev.key === "Tab") { ev.preventDefault(); floatHost().querySelector('[data-k="pf-close"]')?.focus(); }
      return;
    }
    if (ev.key === "Enter" && ev.target.dataset && ev.target.dataset.input === "edit") { ev.preventDefault(); saveEdit(); return; }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return;
    const tag = ev.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ev.target.isContentEditable) return;
    if (ui.dialog || view.calib || view.wizard) return;
    const cmd = SHORTCUTS[ev.key.toLowerCase()];
    if (!cmd) return;
    if (cmd === "calib_open" && view.demo.device !== "pnlink") return;
    ev.preventDefault();
    run(cmd, { who: "操作员 (键盘)" });
  }

  // ===================== 原型演示面板 =====================
  let demoCollapsed = false;
  function renderDemo(v) {
    const d = v.demo;
    const host = $("#demo");
    host.dataset.collapsed = String(demoCollapsed);
    const chk = (key, label, checked) => `<label><input type="checkbox" data-demo="${key}" data-k="demo-${key}"${attr(checked, "checked")}>${label}</label>`;
    const html = demoCollapsed ? `<button type="button" class="demo__toggle" data-demo-toggle aria-expanded="false" data-k="demo-toggle">▸ 原型演示</button>` : `
      <button type="button" class="demo__toggle" data-demo-toggle aria-expanded="true" data-k="demo-toggle">▾ 原型演示 <span class="muted" style="font-weight:400">(不属于设计)</span></button>
      <h5>场景</h5>
      <select class="input" style="height:30px" data-demo="preset" data-k="demo-preset" aria-label="载入场景">
        <option value="">载入场景…</option>${B.presets.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("")}</select>
      <h5>采集设备</h5>
      <button type="button" class="btn btn--secondary" data-demo="press" data-k="demo-press">穿戴者按设备键: 下一拍</button>
      <h5>故障</h5>
      ${chk("robotLink", "机器人链路断开", !d.robotLink)}
      ${chk("inputFault", "输入中断 (右手)", d.inputFault)}
      ${chk("dj06", "DJ06 断连", !d.dj06)}
      ${chk("diskLow", "板端空间不足", d.diskLow)}
      <button type="button" class="btn btn--secondary" data-demo="orphan" data-k="demo-orphan">发现进行中的录制 (#7)</button>
      ${chk("orphanTakeover", "后端可接管", d.orphanTakeover)}
      <h5>下一次</h5>
      ${chk("startTimeout", "开录超时 (结果未知)", d.startTimeout)}
      ${chk("calibFail", "标定失败", d.calibFail)}
      <div>保存结果:</div>
      <div class="demo__row">${[["saved", "已保存"], ["incomplete", "不完整"], ["missing", "缺话题"]].map(([id, l]) => `<label><input type="radio" name="demo-result" data-demo="nextResult" value="${id}" data-k="demo-r-${id}"${attr(d.nextResult === id, "checked")}>${l}</label>`).join("")}</div>
      <p class="demo__note">时长已压缩: 45 秒超时按 5 秒演示, 标定倒计时 2 倍速. 快捷键 B / A / X / S / E / C 可用.</p>`;
    patch(host, html);
  }
  function onDemo(ev) {
    const t = ev.target.closest("[data-demo], [data-demo-toggle]");
    if (!t) return;
    if (t.hasAttribute("data-demo-toggle")) { demoCollapsed = !demoCollapsed; render(); return; }
    const k = t.dataset.demo;
    if (ev.type === "click" && t.tagName === "BUTTON") {
      if (k === "press") B.demo.devicePress().then((r) => r.error && toast(r.error, "warn"));
      if (k === "orphan") B.demo.orphan();
      return;
    }
    if (ev.type !== "change") return;
    if (k === "preset") {
      if (!t.value) return;
      // 载入场景时不弹"自动创建批次"提示: lastMode 置空, 下一次渲染只记录状态.
      Object.assign(ui, { dialog: null, menu: null, edit: null, cl: null, lastMode: null, lastBatchState: null });
      B.reset(t.value);
      t.value = "";
      return;
    }
    if (k === "robotLink") return B.demo.robotLink(!t.checked);
    if (k === "inputFault") return B.demo.inputFault(t.checked);
    if (k === "dj06") return B.demo.dj06(!t.checked);
    if (k === "diskLow") return B.demo.diskLow(t.checked);
    if (k === "nextResult") return B.demo.set("nextResult", t.value);
    B.demo.set(k, t.checked);
  }

  function mount(opts = {}) {
    demoCollapsed = !!opts.demoCollapsed;
    document.addEventListener("click", (ev) => { if (ev.target.closest("#demo")) return onDemo(ev); onClick(ev); });
    document.addEventListener("change", (ev) => { if (ev.target.closest("#demo")) return onDemo(ev); onChange(ev); });
    document.addEventListener("input", onInput);
    document.addEventListener("keydown", onKey);
    // 列表滚动不冒泡, 在捕获阶段统一处理最近操作的渐隐提示.
    document.addEventListener("scroll", (ev) => { if (ev.target.classList && ev.target.classList.contains("lg-list")) syncLogFade(ev.target); }, true);
    window.addEventListener("resize", syncLog);
    B.subscribe(render);
    render();
    setInterval(render, 200); // 过渡窗口等随时间变化的视图, 以及约 5 Hz 的遥测读数
  }

  return { mount, toast };
})();
