// 全屏质检工作区 (设计 §5.2): 顶栏, 右侧 L1–L4 检查清单与结论提交. 回答一个问题: 这一段能不能用.
// 左侧离线回放视图见 qc-viewer.js.
import { fmtDur } from "../mock/format.js";
import { actionBtn, compactTable, outcomeTag } from "./common.js";
import { attr, esc, icon, spin, tag } from "./dom.js";

// 检查清单分区: 采集页分区标题 (.sec) — 图标块 + 小标题 (14 px / 600), 右侧为状态标签与分区内操作.
const qcSec = (id, ico, title, aside, body) => `<section class="qc-sec sec" aria-labelledby="qc-${id}">
  <div class="sec__head"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span><div class="sec__hd"><h3 class="sec__title" id="qc-${id}">${title}</h3></div>${aside ? `<div class="sec__aside">${aside}</div>` : ""}</div>
  <div class="qc-sec__body">${body}</div></section>`;

const backBtn = (k = "qc-back") => `<button type="button" class="btn btn--secondary btn--sm" data-act="qc-back" data-k="${k}">${icon("back", "ico--sm")}返回数据列表</button>`;

export function renderQcTop(q) {
  return `${backBtn()}
    <h1 class="qc-top__title">质检 <span class="tnum">${esc(q.session_id)}</span></h1>
    <span class="qc-top__meta">${esc([q.task, q.batch, fmtDur(q.duration_s), q.ego_applicable ? "含 EGO" : "纯关节"].filter(Boolean).join(" · "))}</span>
    <span class="spacer"></span>
    <span class="tag tag--primary">${icon("lock", "ico--sm")}离线回放 · 不向机器人发送指令</span>`;
}

/** 录制不存在 (已清理或编号有误): [顶栏, 回放区]. */
export function renderQcMissing(id) {
  return [`${backBtn()}<h1 class="qc-top__title">录制不存在</h1>`, `<div class="qc-stage"><p>录制 ${esc(id)} 不存在或已被清理.</p></div>`];
}

// ---------- 右侧检查清单 ----------
function l1Section(q, ui) {
  const l1 = q.l1;
  const pending = l1.items.some((i) => i.pass == null);
  const st = pending ? tag("生成中", "primary") : l1.pass ? tag("通过", "ok") : tag("未通过", "err");
  const items = l1.items.map((i) => `<li class="${i.pass == null ? "is-pending" : i.pass ? "is-ok" : "is-err"}">
      <span class="qc-chk__ico" aria-hidden="true">${i.pass == null ? spin : icon(i.pass ? "check" : "close", "ico--sm")}</span>
      <span><b>${esc(i.label)}</b><span class="qc-chk__d">${esc(i.detail)}</span></span><span class="sr-only">${i.pass == null ? "生成中" : i.pass ? "通过" : "未通过"}</span></li>`).join("");
  const unacked = l1.warnings.filter((w) => !w.acked).length;
  const warns = l1.warnings.length ? `<div class="qc-warns"><h4>回放报告告警 ${l1.warnings.length} 条${unacked ? ` · <span class="tone-warn">${unacked} 条待确认</span>` : " · 已全部确认"}</h4>
      <ul>${l1.warnings.map((w) => `<li><span class="qc-warns__t">${esc(w.zh)}
          <button type="button" class="btn btn--link btn--sm" aria-expanded="${!!ui.qc.open[`en-${w.key}`]}" data-act="qc-open" data-key="en-${esc(w.key)}" data-k="en-${esc(w.key)}">原文</button>
          ${ui.qc.open[`en-${w.key}`] ? `<code class="dp-warns__en">${esc(w.en)}</code>` : ""}</span>
        <label class="qc-ack"><input type="checkbox" class="dp-check" data-act="qc-ack" data-key="${esc(w.key)}" data-k="ack-${esc(w.key)}"${attr(w.acked, "checked")}><span>已确认无影响</span></label></li>`).join("")}</ul>
      <p class="help">报告告警不含时刻, 不提供定位. 缓存重建后需重新确认.</p></div>` : "";
  return qcSec("l1", "shield", "L1 完整性", st, `<ul class="qc-chk">${items}</ul>${warns}`);
}

const L2_COLS = ["话题", { label: "消息数", num: true }, { label: "频率 Hz", num: true }, { label: "最大间隔 ms", num: true },
  { label: "超时缺口", num: true, title: "超过新鲜度阈值 (100 ms, 双手 250 ms) 的间隔次数" }, { label: "序号缺口", num: true, title: "仅 EGO 话题带设备序号" }, { label: "非数值", num: true }];
const l2Cells = (r) => [`<span title="${esc(r.topic)}">${esc(r.label)}</span>`, r.count.toLocaleString("en-US"), r.hz, r.max_gap ?? "—", r.stale, r.seq ?? "—", r.nonfinite];

function l2Section(q, ui) {
  const open = !!ui.qc.open.l2;
  const rows = q.l2.rows;
  const table = rows.length ? `<div class="qc-table-wrap">${compactTable(L2_COLS, rows.map(l2Cells), { cls: "qc-l2" })}</div>
    ${q.l2.videos.length ? `<p class="qc-videos">${icon("film", "ico--sm")}双目视频: ${q.l2.videos.map((v) => `${esc(v.label)} <b class="tnum">${v.frames}</b> 帧 / <span class="tnum">${v.duration}</span> s`).join("; ")}</p>` : ""}
    <p class="help">只展示数值与报告告警, 不做合格 / 不合格判定 (阈值由数据使用方决定). "质量为 0"的时段请在回放视图 Quality 页签目检.</p>
    ${q.l2.hasEgo ? `<p class="help">机器人时钟与 EGO 时钟未自动跨设备同步, 请勿据此评判跨设备同步精度.</p>` : ""}` : `<p class="help">回放报告生成后显示.</p>`;
  return qcSec("l2", "activity", "L2 信号质量",
    `<button type="button" class="btn btn--link btn--sm" aria-expanded="${open}" data-act="qc-open" data-key="l2" data-k="qc-l2-toggle">${open ? "收起" : `查看各路数值 (${rows.length} 路)`} ${icon(open ? "chevron" : "chevronRight", "ico--sm")}</button>`,
    open ? table : "");
}

function l3Section(q) {
  const done = q.l3.filter((i) => i.checked).length;
  return qcSec("l3", "film", "L3 内容目检",
    `<span class="muted tnum">${done} / ${q.l3.length}</span><button type="button" class="btn btn--secondary btn--sm" data-act="qc-l3-all" data-k="qc-l3-all"${attr(done === q.l3.length, "disabled")}>全部正常</button>`,
    `<div class="qc-l3">${q.l3.map((i) => `<label class="check"><input type="checkbox" data-act="qc-l3" data-key="${i.key}" data-k="l3-${i.key}"${attr(i.checked, "checked")}><span>${esc(i.label)}</span></label>`).join("")}</div>`);
}

function l4Section(q, ui) {
  const l4 = q.l4;
  const marks = l4.marks.length ? `<ul class="qc-marks">${l4.marks.map((m) => `<li><button type="button" class="dp-mark dp-mark--btn tnum${ui.qc.highlight === m.elapsed_s ? " is-hl" : ""}" data-act="qc-mark" data-t="${m.elapsed_s}" data-at="${esc(m.at)}" data-k="mk-${m.elapsed_s}" title="定位到该时刻">${icon("flag", "ico--sm")}${esc(m.at)}</button><span>${esc(m.tag)}</span></li>`).join("")}</ul>` : `<span class="muted">无</span>`;
  return qcSec("l4", "flag", "L4 任务结果", `<span class="help">来自采集页段验收 (只读)</span>`, `
    <dl class="dp-kv">
      <dt>采集结论</dt><dd>${outcomeTag(l4.outcome, l4.field_redo)}</dd>
      <dt>穿戴者</dt><dd>${esc(l4.wearer || "—")}</dd>
      <dt>现场备注</dt><dd>${l4.note ? esc(l4.note) : `<span class="muted">无</span>`}</dd>
      <dt>异常标记</dt><dd>${marks}${ui.qc.seekHint ? `<p class="help" role="status">${esc(ui.qc.seekHint)}</p>` : ""}</dd>
    </dl>`);
}

function historySection(q) {
  if (!q.history.length) return "";
  return qcSec("hist", "history", "历史质检记录", `<span class="help">只追加, 不覆盖</span>`,
    `<ol class="dp-revs">${q.history.map((h) => `<li><b>#${h.revision}</b> ${tag(h.text, h.tone)} <span class="tnum muted">${esc(h.time)}</span> · 质检人 ${esc(h.operator)}${h.ranges.length ? ` · ${esc(h.ranges.join(", "))}` : ""}${h.reason ? ` · ${esc(h.reason)}` : ""}</li>`).join("")}</ol>`);
}

export function renderPanelBody(q, ui) {
  return `${l1Section(q, ui)}${l2Section(q, ui)}${l3Section(q)}${l4Section(q, ui)}${historySection(q)}`;
}

const fieldError = (msg, alert = false) => (msg ? `<p class="field-error"${alert ? ' role="alert"' : ""}>${esc(msg)}</p>` : "");

/** 保存后的下一步: 合格 → 标记已归档; 不合格 → 安排重采; 均可返回列表检查下一段. */
function savedBar(q, saved) {
  const label = q.conclusions.find((c) => c.id === saved.conclusion).label;
  const archive = saved.conclusion === "passed" && !q.archived
    ? `<button type="button" class="btn btn--primary btn--sm" data-act="action" data-action="archive" data-id="${esc(q.session_id)}" data-k="qc-archive">标记已归档</button>` : "";
  const redo = saved.conclusion === "rejected" ? actionBtn(q.redo_action, { id: q.session_id, cls: "btn--primary", size: "btn--sm", k: "qc-redo" }) : "";
  return `<div class="qc-saved" role="status">${icon("okCircle", "ico--sm")}<span>已保存第 ${saved.revision} 次质检记录 · ${esc(label)}</span>
    <span class="qc-saved__acts">${archive}${redo}
      <button type="button" class="btn btn--secondary btn--sm" data-act="qc-next" data-k="qc-next">返回列表检查下一段</button></span></div>`;
}

function conclusionRadios(q, f) {
  return q.conclusions.map(({ id, label }) => `<label class="ios-seg__opt"${q.suggested === id ? ' title="建议结论: L1 不通过 → 不合格; 通过但有告警 → 有条件可用; 否则合格"' : ""}>
      <input type="radio" name="qc-concl" value="${id}" data-act="qc-input" data-field="conclusion" data-k="qc-c-${id}"${attr(f.conclusion === id, "checked")}>
      <span>${label}</span>${q.suggested === id ? `<span class="qc-sugg">建议</span>` : ""}</label>`).join("");
}

export function renderPanelFoot(q, ui) {
  const f = ui.qc.form;
  const e = ui.qc.errors || {};
  const busy = ui.busy.has("qc_save");
  const needReason = f.conclusion && f.conclusion !== "passed";
  const noOperator = !f.operator.trim();
  const ranges = f.conclusion === "conditional" ? `<label class="ios-row"><span class="ios-row__k">时间段<span class="req">*</span></span>
      <input class="ios-input tnum" placeholder="如 00:12-00:18, 多段用逗号分隔" data-act="qc-input" data-field="ranges" value="${esc(f.ranges)}" data-k="qc-ranges" autocomplete="off"></label>` : "";
  return `${ui.qc.saved ? savedBar(q, ui.qc.saved) : ""}<form class="dp-form qc-form" data-act="qc-form" novalidate>
    <p class="ios-list__head" id="qc-concl-k">结论${q.suggested ? ` · 建议: ${esc(q.suggested_text)}` : ""}</p>
    <div class="ios-seg qc-concls" role="radiogroup" aria-labelledby="qc-concl-k">${conclusionRadios(q, f)}</div>
    ${fieldError(e.conclusion)}
    ${q.l4.failed_hint && f.conclusion !== "rejected" ? `<p class="help tone-warn">${esc(q.l4.failed_hint)}</p>` : ""}
    <div class="ios-group">
      ${ranges}
      <label class="ios-row ios-row--top"><span class="ios-row__k">原因${needReason ? `<span class="req">*</span>` : ""}</span>
        <textarea class="ios-input" rows="2" placeholder="${needReason ? "必填: 写明不可用或需注意的原因" : "可选"}" data-act="qc-input" data-field="reason" data-k="qc-reason">${esc(f.reason)}</textarea></label>
      <label class="ios-row"><span class="ios-row__k">质检人<span class="req">*</span></span><input class="ios-input" placeholder="填写姓名" data-act="qc-input" data-field="operator" value="${esc(f.operator)}" data-k="qc-operator" autocomplete="off"></label>
    </div>
    ${fieldError(e.ranges)}${fieldError(e.reason)}
    ${noOperator ? `<p class="help">请填写质检人后保存 (系统无账号体系, 默认填入上次输入).</p>` : fieldError(e.operator)}
    <button type="submit" class="btn btn--primary btn--block qc-save${busy ? " is-busy" : ""}" data-k="qc-save"${attr(busy || noOperator, "disabled")} title="${noOperator ? "请先填写质检人" : ""}">${busy ? spin : ""}保存质检结论</button>
    ${fieldError(e.form, true)}
  </form>`;
}
