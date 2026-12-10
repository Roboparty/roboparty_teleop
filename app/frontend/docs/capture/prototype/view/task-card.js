import { attr, icon, spin } from "./markup.js";

// 左栏任务卡 (准备清单, 批次前检查, 单段采集流程, 段验收) 共用的布局组件.
// 参数中的 title / sub / aside / body / foot / label 等均为已转义的 HTML.

// 卡片外壳: 标题 / 内容 (.panel__body) / 主操作 (.panel__foot) 三段.
// 卡片与右侧预览等高, 内容超高时只有 .panel__body 上下滚动, 主操作始终在卡片底部同一位置.
// foot 为空时不渲染底部 (如未就绪的准备清单: 没有主按钮, 各项自带操作).
export function taskPanel({ cls, labelledby, attrs = "", head, body, foot, footCls = "" }) {
  return `<section class="card ${cls}" aria-labelledby="${labelledby}"${attrs}>
    ${head}
    <div class="panel__body">${body}</div>
    ${foot ? `<footer class="panel__foot${footCls ? ` ${footCls}` : ""}">${foot}</footer>` : ""}
  </section>`;
}

// 顶部标题 (标题 + 状态标签, 卡片纯白底), 用于准备清单, 批次前检查, 单段采集流程, 段验收. sub 为可选的一句说明, 目前各卡都不使用.
export function panelHero({ id, title, tags = "", aside = "", sub = "" }) {
  return `<header class="panel-hero">
    <div class="panel-hero__row"><h3 class="card__title" id="${id}">${title}</h3>${tags}${aside ? `<span class="spacer"></span>${aside}` : ""}</div>
    ${sub ? `<p class="panel-hero__sub">${sub}</p>` : ""}</header>`;
}

// 主操作按钮: 卡片底部的大按钮 (btn--xl, 图标在文字左侧, 居中). 处理中时前置图标换成转圈.
// kind: btn--primary / btn--secondary / btn--warn; attrs 为额外属性 (data-*, aria-*, title).
export function xlButton({ label, lead = "", kind = "btn--primary", busy = false, disabled = false, attrs = "" }) {
  return `<button type="button" class="btn ${kind} btn--xl btn--center${busy ? " is-busy" : ""}"${attrs}${attr(disabled, "disabled")}><span class="btn__label">${busy ? spin : lead}${label}</span></button>`;
}

// 段号标签: "第 N 段" + 首段的"试采". 单段采集流程与段验收的标题带共用.
export function segTags(seq, trial) {
  return `<span class="tag tag--seg">第 ${seq} 段</span>${trial ? `<span class="tag tag--seg tag--primary" title="每个批次的第一段默认为试采">试采</span>` : ""}`;
}

// 内容分区: 图标 + 小标题开头 (sub 为可选的一句说明, 目前各卡都不使用, 保持简洁), 内容与小标题文字左对齐.
export function section({ ico, title, sub = "", aside = "", body, cls = "" }) {
  return `<section class="sec ${cls}">
    <header class="sec__head${sub ? "" : " sec__head--solo"}"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span>
      <div class="sec__hd"><h4 class="sec__title">${title}</h4>${sub ? `<p class="sec__sub">${sub}</p>` : ""}</div>${aside}</header>
    <div class="sec__body">${body}</div></section>`;
}

// 资源图例: 图标 + 名称 + 数值. tone: ok / warn / err, 只改变图标底色与数值颜色.
export function resItem(ico, k, v, { tone = "", sub = "" } = {}) {
  return `<div class="res${tone ? ` is-${tone}` : ""}"><span class="res__ico" aria-hidden="true">${icon(ico)}</span>
    <span class="res__txt"><span class="res__k">${k}</span><span class="res__v tnum">${v}${sub ? `<span class="res__sub">${sub}</span>` : ""}</span></span></div>`;
}
