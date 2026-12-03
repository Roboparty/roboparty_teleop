import { icon } from "./markup.js";

// 批次前检查, 单段采集流程, 段验收共用: 顶部标题带 (浅蓝渐变底, 标题 + 状态标签 + 一句说明),
// 其下按内容分成若干分区, 每个分区以 图标 + 小标题 + 一句说明 开头, 内容与小标题文字左对齐;
// 主操作固定在卡片底部 (.panel__foot); 标题与主操作之间的内容放进 .panel__body, 内容超高时只有这一段滚动. title / sub / aside / body 均为已转义的 HTML.
export function panelHero({ id, title, tags = "", aside = "", sub = "" }) {
  return `<header class="panel-hero">
    <div class="panel-hero__row"><h3 class="card__title" id="${id}">${title}</h3>${tags}${aside ? `<span class="spacer"></span>${aside}` : ""}</div>
    ${sub ? `<p class="panel-hero__sub">${sub}</p>` : ""}</header>`;
}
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
