import { esc, icon, spin } from "./markup.js";

function renderLinks(telemetry) {
  return telemetry.map((t) => `<span class="link-pill link-pill--${t.state}"><span class="sb-dot" aria-hidden="true"></span><b>${esc(t.name)}</b> <span class="tnum" data-live="tele-${t.ch}">—</span></span>`).join("");
}

function previewFigures(p) {
  return `<div class="pv-diagram"><div class="pv-figures"><svg viewBox="76 0 360 246" role="img" aria-label="人体骨架与机器人目标示意">
    <g class="pv-fig pv-human">
      <circle cx="150" cy="62" r="18"/>
      <path d="M150 80v86"/>
      <path class="arm-l" d="M150 96l-44 40"/>
      <path class="arm-r" d="M150 96l44 40"/>
      <path d="M150 166l-26 68M150 166l26 68"/>
    </g>
    <g class="pv-fig pv-robot">
      <rect class="solid" x="324" y="40" width="32" height="30" rx="7"/>
      <rect class="solid" x="314" y="78" width="52" height="82" rx="9"/>
      <path class="arm-l" d="M314 100l-30 46"/>
      <path class="arm-r" d="M366 100l30 46"/>
      <path d="M328 160l-4 74M352 160l4 74"/>
    </g>
  </svg><div class="pv-captions"><span class="pv-caption">人体骨架${p.human ? "" : " (无数据)"}</span><span class="pv-caption pv-caption--robot">机器人目标</span></div></div></div>`;
}

function previewPlaceholder(p) {
  if (p.state === "failed") {
    return `<div class="pv-placeholder" role="status">
      ${icon("alert")}
      <span class="pv-placeholder__title">3D 预览启动失败</span>
      <span class="pv-placeholder__sub">${esc(p.error || "请查看待机预览日志并重启应用")}</span>
    </div>`;
  }
  if (p.mockMode) {
    return `<div class="pv-placeholder" role="status">
      <span class="pv-placeholder__title">3D 预览未启动</span>
      <span class="pv-placeholder__sub">当前为模拟模式, 启动真实模式后将自动加载机器人 3D 预览</span>
    </div>`;
  }
  return `<div class="pv-placeholder" role="status">
    ${spin}
    <span class="pv-placeholder__title">正在加载 3D 预览…</span>
    <span class="pv-placeholder__sub">等待机器人三维视图就绪</span>
  </div>`;
}

function previewStageInner(p) {
  const emptyText = p.device ? `${p.device} 已连接, 暂无人体数据` : "尚未连接输入设备, 暂无人体数据";
  const stageBody = p.available ? previewFigures(p) : previewPlaceholder(p);
  const showBanners = p.publishOff || (!p.human && p.available);
  const banners = showBanners
    ? `<div class="pv-banners">
        ${p.publishOff ? `<div class="pv-overlay" role="status">${icon("alert")}发布许可已关闭: 目标不会发给机器人</div>` : ""}
        ${!p.human && p.available ? `<div class="pv-empty">${esc(emptyText)}</div>` : ""}
      </div>`
    : "";
  return `${stageBody}${banners}`;
}
// 标题 (实时预览 · 只读 · 设备) 与说明文字: 右栏预览卡与展开的预览窗共用, 只有标题的样式类与 id 不同.
function previewTitle(p, { id, cls }) {
  return `<h3 class="${cls}" id="${id}">实时预览 <span class="tag">只读</span></h3>${p.device ? `<span class="tag">${esc(p.device)}</span>` : ""}`;
}
const PREVIEW_NOTE = `<p class="pv-note">${icon("info", "ico--sm")}显示的是目标, 不是机器人实际姿态</p>`;
function previewClasses(p) {
  const cls = [p.human ? "pv--live" : "pv--nohuman"];
  if (p.robotFollow) cls.push("pv--follow");
  if (p.heldCh) cls.push(`pv--hold-${p.heldCh}`);
  return cls;
}
// 右栏预览卡: 所有模式结构相同 (标题, 画布, 说明, 实时链路), 右上角按钮的外观也相同 (展开图标, 标题栏图标按钮 head-btn).
// 只有放大方式不同: 录制中放大为全屏 (快捷键照常可用); 其余模式展开为居中的模态预览窗 (打开期间快捷键暂停).
// 放大后 (全屏或展开窗) 右上角都是同一个"收起预览 (Esc)"按钮.
// 放大只由右上角按钮触发; 画布本身用于拖动视角, 点击画布不放大.
export function renderPreview(v, { fullscreen = false, isFullscreen = false, verify = false } = {}) {
  const p = v.preview;
  const cls = ["card", "pv", ...previewClasses(p)];
  if (verify) cls.push("pv--verify");
  const links = renderLinks(v.telemetry);
  const reloadBtn = p.available
    ? `<button type="button" class="head-btn" data-act="ui" data-ui="pv-reload" data-k="pv-reload" aria-label="重新加载预览画面" title="重新加载预览画面 (不重启遥操)">${icon("refresh")}</button>`
    : "";
  const zoomBtn = !fullscreen
    ? `<button type="button" class="head-btn" data-act="ui" data-ui="float-open" data-k="pv-float" aria-haspopup="dialog" aria-label="展开预览" title="展开预览">${icon("expand")}</button>`
    : isFullscreen
      ? `<button type="button" class="head-btn" data-act="ui" data-ui="fullscreen" data-k="pv-full" aria-label="收起预览 (Esc)" title="收起预览 (Esc)">${icon("close")}</button>`
      : `<button type="button" class="head-btn" data-act="ui" data-ui="fullscreen" data-k="pv-full" aria-label="展开预览" title="展开预览 (全屏, 快捷键照常可用)">${icon("expand")}</button>`;
  return `<section class="${cls.join(" ")}" aria-labelledby="pv-title">
    <header class="card__head">${previewTitle(p, { id: "pv-title", cls: "card__title" })}${verify ? `<span class="tag tag--primary">待核对</span>` : ""}<span class="spacer"></span>${reloadBtn}${zoomBtn}</header>
    <div class="pv-stage${p.available ? " pv-stage--drag" : ""}">
      ${previewStageInner(p)}
    </div>
    ${PREVIEW_NOTE}
    <div class="pv-links"><span class="pv-links__k" title="约 5 Hz 刷新. 任一路异常时变为错误色并写明是哪一路.">实时链路</span>${links}</div>
  </section>`;
}

export function renderFloat(v) {
  const p = v.preview;
  const links = renderLinks(v.telemetry);
  return `<header class="pf-head">
      ${previewTitle(p, { id: "pf-title", cls: "pf-title" })}
      <span class="spacer"></span>
      <button type="button" class="head-btn" data-act="ui" data-ui="float-close" data-k="pf-close" aria-label="收起预览 (Esc)" title="收起预览 (Esc)">${icon("close")}</button>
    </header>
    <div class="pv ${previewClasses(p).join(" ")}">
      <div class="pv-stage pf-stage">${previewStageInner(p)}</div>
    </div>
    <footer class="pf-foot">
      ${PREVIEW_NOTE}
      <div class="pf-links">${links}</div>
    </footer>`;
}
