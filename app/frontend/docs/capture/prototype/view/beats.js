import { attr, esc, icon, keyHint, keyShortcut, spin } from "./markup.js";
import { panelHero, resItem, section, segTags, taskPanel, xlButton } from "./task-card.js";

// 单段采集流程的布局按"操作发生在哪里"分区:
// - 标题栏右上角: 段级的低频 / 兜底操作 ("更多": 一键收尾, 重新标定, 更换穿戴者) — 与当前步骤无关, 不和主流程抢位置.
// - 录制分区: "标记异常" 记录的是录制内的当前时刻, 放在录制时长旁边, 只在录制中出现.
// - 流程进度: 当前步骤的说明, 主按钮不可用的原因, 各步骤的快捷键 (键盘 / 穿戴者设备) 都放在对应的步骤上.
// - 底部 (.panel__foot): 只放推进流程的按钮, 与准备清单, 批次前检查的主按钮同一位置, 同一样式 (btn--xl, 图标在文字左侧, 居中).

// 各步骤主按钮的前置图标; 处理中时换成转圈. 与"开始本批次 (play)", "进入批次前检查 (next)"同一套写法.
const LEAD = {
  record_start: icon("dot", "ico--fill"),
  follow: icon("play", "ico--fill"),
  restore: icon("undo", "ico--lead"),
  stop_save: icon("save", "ico--lead"),
  refresh_status: icon("refresh", "ico--lead"),
  open_review: icon("next", "ico--lead"),
  wizard_open: icon("next", "ico--lead"), // 体验批次录完: 结束体验
};
// 命令落在第几步 (0 起), 快捷键标在这一步上.
const BEAT_OF = { follow: 0, record_start: 1, stop_save: 2, restore: 3 };
const keysText = (keys) => keys.map((k) => `${k.dev} ${k.key}`).join(" / ");

// 底部流程按钮. primary 为蓝底主按钮; secondary 为同尺寸的白底按钮 (如"直接复原"), 两者并排时主按钮在右, 更宽.
// tone: "warn" 为提醒色 (采集模块的橙色) 实底按钮, 用于保存后仍在跟随时的"复原", 强调这一步不能忘.
function flowButton(p, { secondary = false, k }) {
  const busy = p.processing;
  const live = p.enabled && !busy;
  const keys = live && p.keys && p.keys.length ? keysText(p.keys) : "";
  const described = [!p.enabled && p.reason ? "beats-reason" : "", live && p.cmd === "restore" ? "beats-restore-note" : ""].filter(Boolean).join(" ");
  return xlButton({
    label: `${esc(p.label)}${live ? keyHint(p.keys) : ""}`, lead: LEAD[p.cmd] || "", busy, disabled: !p.enabled || busy,
    kind: p.tone === "warn" && !secondary ? "btn--warn" : secondary ? "btn--secondary" : "btn--primary",
    attrs: `${p.cmd ? ` data-act="cmd" data-cmd="${p.cmd}"` : ""} data-k="${k}"${attr(described, "aria-describedby", described)}${live ? keyShortcut(p.keys) : ""}${attr(keys, "title", keys && `快捷键: ${keys}`)}`,
  });
}
// 菜单项不可用时用 aria-disabled: 仍可用方向键聚焦并读到原因 (原因替换说明文字显示).
// key: 有键盘快捷键时在标题后标出按键 (与准备清单中的同一操作一致).
function menuItem(cmd, title, sub, g, key = "") {
  const disabled = g && g.hard;
  return `<button type="button" class="menu__item" role="menuitem" tabindex="-1" data-act="cmd" data-cmd="${cmd}" data-k="more-${cmd}"${attr(disabled, "aria-disabled", "true")}${attr(key, "aria-keyshortcuts", key)}>
    <b>${esc(title)}${key ? ` <kbd aria-hidden="true">${esc(key)}</kbd>` : ""}</b><span>${esc(disabled ? g.hard : sub)}</span></button>`;
}

export function renderBeats(v, menu) {
  const bt = v.beats;
  const capturing = v.mode === "capturing" || v.mode === "saving";
  const seg = v.seg;
  const tags = seg ? segTags(seg.seq, seg.trial) : v.batch ? segTags(v.batch.total + 1, v.batch.total === 0) : "";

  // 标题栏右上角: 段级"更多"操作, 向下展开.
  const m = v.more;
  const more = `<div class="menu menu--down">
    <button type="button" class="head-btn" aria-haspopup="menu" aria-expanded="${menu === "more"}" aria-label="更多段操作" title="更多段操作" data-act="ui" data-ui="menu" data-menu="more" data-k="more">${icon("more")}</button>
    ${menu === "more" ? `<div class="menu__pop" role="menu" aria-label="更多段操作">
      ${menuItem("wrap_up", "一键收尾", "停止并保存 → 复原, 不等保存结果. 不等于停机, 紧急情况请用板端手柄", m.wrap_up)}
      ${menuItem("recalibrate", m.recalibLabel, "重新标定后需重新核对预览. 该段 (如在录) 通常不合格", m.recalibrate, v.demo.device === "pico" ? "" : "C")}
      ${menuItem("change_wearer", "更换穿戴者", "更换后需重新标定并核对预览", m.change_wearer)}
    </div>` : ""}</div>`;
  const hero = panelHero({ id: "beats-title", title: "单段采集流程", aside: `${tags}${more}` });

  // 录制: 计时与录制编号以资源图例展示, 右上角为录制状态; 录制中时旁边是"标记异常" (标的是录制内的当前时刻).
  const live = capturing && seg && seg.sessionId;
  // 已保存, 尚未进入验收: 录制分区保留刚保存的这段 (时长, 编号), 不回到空白的"待录制".
  const saved = !seg && v.review && !v.review.opened ? v.review : null;
  const savedOk = saved && !saved.error;
  const recTag = saved ? (savedOk ? `<span class="tag tag--ok">${icon("check", "ico--sm")}已保存</span>` : `<span class="tag tag--err">${esc(saved.error.title)}</span>`)
    : v.recUnknown ? `<span class="tag tag--warn">状态未知</span>`
    : v.mode === "saving" ? `<span class="tag tag--primary">${spin}保存中</span>`
    : live ? `<span class="tag tag--rec"><i class="rec-dot" aria-hidden="true"></i>录制中</span>`
    : `<span class="tag">待录制</span>`;
  const mark = live && v.mode !== "saving" ? `<div class="menu menu--down">
    <button type="button" class="btn btn--secondary btn--sm" aria-haspopup="dialog" aria-expanded="${menu === "mark"}" data-act="ui" data-ui="menu" data-menu="mark" data-k="mark"${attr(!v.markEnabled, "disabled")} title="标记录制内当前时刻的异常">${icon("flag", "ico--sm")}标记异常</button>
    ${menu === "mark" ? `<div class="menu__pop" role="dialog" aria-label="标记异常"><p class="menu__head">选择标签</p>
      <div class="chips" role="group" aria-label="异常标签 (可多选)">${v.markTags.map((t) => `<button type="button" class="chip" aria-pressed="${v.markedTags.includes(t)}" data-act="mark" data-tag="${esc(t)}" data-k="mark-${esc(t)}">${esc(t)}</button>`).join("")}</div></div>` : ""}</div>` : "";
  const rec = section({
    ico: "timer", title: "录制", aside: `<div class="sec__aside">${recTag}${mark}</div>`, cls: v.recUnknown ? "is-stale" : "",
    body: `<div class="res-group res-group--rec">
        ${resItem("hourglass", "录制时长", live ? `<b data-live="rec-elapsed">00:00</b>` : saved ? `<b>${esc(saved.durationText)}</b>` : `<b>—</b>`, { tone: live && !v.recUnknown ? "rec" : "" })}
        ${resItem("hash", "录制编号", seg && seg.sessionId ? `<span class="res__code">${esc(seg.sessionId)}</span>` : saved ? `<span class="res__code">${esc(saved.sessionId)}</span>` : `<span class="muted">开录后生成</span>`)}
      </div>
      ${v.recUnknown ? `<div class="sec-alert">${icon("alert", "ico--sm")}<span>板端可能仍在录制</span></div>` : ""}`,
  });

  // 流程进度: 可用的流程按钮把快捷键标到它推进的那一步上; 当前步骤说明与不可用原因放在列表下方.
  const actions = v.resultUnknown ? [] : [bt.primary, bt.alt].filter((p) => p && p.cmd && p.enabled && !p.processing && p.keys && p.keys.length);
  const keysAt = {};
  actions.forEach((p) => { if (p.cmd in BEAT_OF) keysAt[BEAT_OF[p.cmd]] = p.keys; });
  const beatKeys = (i) => keysAt[i] ? `<span class="beat__keys" aria-label="快捷键 ${esc(keysText(keysAt[i]))}">${keysAt[i].map((k) => `<kbd>${esc(k.dev)} ${esc(k.key)}</kbd>`).join("")}</span>` : "";
  const reason = !v.resultUnknown && bt.primary && bt.primary.reason;
  // 复原按钮可用时, 旁边标明"不等于停机" (Part IV 4.4.4 安全边界就近说明).
  const restoreShown = [bt.primary, bt.alt].some((p) => p && p.cmd === "restore" && p.enabled && !p.processing);
  const hints = [
    bt.note ? `<p class="panel-note${v.recUnknown || bt.noteWarn || /恢复/.test(bt.note) ? " is-warn" : ""}">${icon("info", "ico--sm")}<span>${esc(bt.note)}</span></p>` : "",
    reason ? `<p class="panel-note is-muted" id="beats-reason">${icon("info", "ico--sm")}<span>${esc(reason)}</span></p>` : "",
    restoreShown ? `<p class="panel-note is-muted" id="beats-restore-note">${icon("shield", "ico--sm")}<span>${esc(v.restoreNote)}</span></p>` : "",
  ].join("");
  const steps = section({
    ico: "steps", title: "流程进度",
    body: `<ol class="beats${v.recUnknown ? " is-gray" : ""}" aria-label="流程进度">${bt.steps.map((st, i) => `<li class="beat beat--${st.state}${st.tone ? ` beat--${st.tone}` : ""}"${attr(st.state === "active" || st.state === "processing", "aria-current", "step")}>
    <span class="beat__dot" aria-hidden="true">${st.state === "done" ? icon("check", "ico--sm") : st.state === "processing" ? spin : st.state === "active" ? "" : st.n}</span>
    <span class="beat__label">${esc(st.label)}</span><span class="beat__meta"><span>${esc(st.meta || (st.state === "next" ? "下一步" : ""))}</span>${beatKeys(i)}</span></li>`).join("")}</ol>${hints}`,
  });

  // 结果未知: 说明放在内容区顶部, 底部是"刷新状态"; 机器人已在跟随时并排保留"直接复原".
  const unknown = v.resultUnknown ? `<div class="unknown-card" role="alert"><h4>${icon("alert")}结果未知</h4>
      <p>未能确认是否已开始录制 (45 秒无结果). 在状态确认前, 机器人已在跟随, 请穿戴者保持站稳, 不要开始执行任务.</p>
      <p class="help">不提供重试开录. 刷新后仍不确定时查看诊断.</p></div>` : "";

  let foot;
  if (v.resultUnknown) {
    const rs = bt.alt && bt.alt.cmd === "restore" ? flowButton(bt.alt, { secondary: true, k: "alt" }) : "";
    foot = `${rs}${flowButton({ cmd: "refresh_status", label: "刷新状态", enabled: true }, { k: "refresh" })}`;
  } else if (bt.primary) {
    const altBtn = bt.alt ? flowButton(bt.alt, { secondary: true, k: "alt" }) : "";
    const mainBtn = flowButton(bt.primary, { k: "primary" });
    // primaryFirst: 主按钮在左 (如保存后仍在跟随: 复原 | 进入验收), 仍是较宽的一侧.
    foot = bt.primaryFirst ? `${mainBtn}${altBtn}` : `${altBtn}${mainBtn}`;
  } else {
    foot = "";
  }
  return taskPanel({
    cls: "panel panel--beats", labelledby: "beats-title", head: hero, body: `${unknown}${rec}${steps}`,
    foot: `<div class="flow-actions${bt.alt ? ` flow-actions--pair${bt.primaryFirst ? " flow-actions--lead" : ""}` : ""}">${foot}</div>`,
  });
}
