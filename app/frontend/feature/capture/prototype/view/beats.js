import { attr, esc, icon, spin } from "./markup.js";
import { panelHero, resItem, section } from "./task-card.js";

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
export function renderBeats(v, menu) {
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
    <button type="button" class="btn btn--secondary" aria-haspopup="menu" aria-expanded="${menu === "more"}" data-act="ui" data-ui="menu" data-menu="more" data-k="more">更多 ${icon("chevron", "ico--sm")}</button>
    ${menu === "more" ? `<div class="menu__pop" role="menu" aria-label="更多操作">
      ${menuItem("wrap_up", "一键收尾", "复原 → 等过渡结束 → 停止并保存. 不等于停机, 紧急情况请用板端手柄", m.wrap_up)}
      ${menuItem("recalibrate", m.recalibLabel, "重新标定后需重新核对预览. 该段 (如在录) 通常不合格", m.recalibrate)}
      ${menuItem("change_wearer", "更换穿戴者", "更换后需重新标定并核对预览", m.change_wearer)}
      ${menuItem("stop_only", "仅停止录制", "不复原, 需确认", m.stop_only)}
    </div>` : ""}</div>`;
  const mark = `<div class="menu">
    <button type="button" class="btn btn--secondary" aria-haspopup="true" aria-expanded="${menu === "mark"}" data-act="ui" data-ui="menu" data-menu="mark" data-k="mark"${attr(!v.markEnabled, "disabled")} title="${v.markEnabled ? "标记录制内当前时刻的异常" : "仅在录制中可标记"}">${icon("flag", "ico--sm")}标记异常</button>
    ${menu === "mark" ? `<div class="menu__pop" role="dialog" aria-label="标记异常"><p class="menu__head">选择标签, 自动带上录制内时刻</p>
      <div class="chips">${v.markTags.map((t) => `<button type="button" class="chip" data-act="mark" data-tag="${esc(t)}" data-k="mark-${esc(t)}">${esc(t)}</button>`).join("")}</div></div>` : ""}</div>`;
  // 下一步 (主操作) 与辅助操作固定在卡片底部, 与批次前检查的"开始本批次"同一位置.
  return `<section class="card panel" aria-labelledby="beats-title">${hero}<div class="panel__body">${rec}${steps}</div>
    <div class="panel__foot"><p class="panel__foot-k">${icon("next", "ico--sm")}下一步</p>${note}${next}<div class="panel-actions">${more}${mark}</div></div></section>`;
}
