// 独立确认层 (设计 §1.2, §4.2, §6): 标记已归档, 生成平滑版本, 两阶段清理 (选择范围 → 确认页 → 逐项执行 → 汇总).
// 取消 / 关闭只在右上角叉号 (同 Esc, 点遮罩同样视为取消), 底部只放一个主按钮.
import { fmtClock, shortId } from "../mock/format.js";
import { attr, closeBtn, esc, icon, spin } from "./dom.js";

function modal({ title, body, foot = "", role = "dialog", wide = false, describedby = "", dismissible = true }) {
  return `<div class="modal-backdrop"${dismissible ? ' data-act="dialog-cancel" data-self="1"' : ""}><div class="modal${wide ? " modal--wide" : ""}" role="${role}" aria-modal="true" aria-labelledby="dlg-title"${attr(describedby, "aria-describedby", describedby)}>
    <header class="modal__head"><h3 class="modal__title" id="dlg-title">${title}</h3><span class="spacer"></span>${closeBtn('data-act="dialog-cancel"', "取消", "dlg-close")}</header>
    ${body}
    ${foot ? `<div class="modal__foot">${foot}</div>` : ""}</div></div>`;
}
const fieldError = (msg) => (msg ? `<p class="field-error" role="alert">${esc(msg)}</p>` : "");
const busyAttr = (busy) => `${busy ? " is-busy" : ""}"${attr(busy, "disabled")}`;

function archiveDialog(d) {
  const e = d.errors || {};
  return modal({
    title: "标记已归档",
    body: `<p class="modal__text">录制 <span class="dp-code">${esc(d.id)}</span>${d.legacy ? " (旧格式, 不要求质检)" : ""}</p>
      <form class="dp-form" data-act="dialog-form" novalidate>
        <label class="check"><input type="checkbox" data-act="dlg-input" data-field="confirmed" data-k="ar-confirm"${attr(d.confirmed, "checked")}${attr(!d.confirmed, "data-autofocus")}>
          <span>我已将该数据留存到团队存储 <span class="muted">(系统仅记录归档状态, 不会拷贝或上传文件)</span></span></label>
        ${fieldError(e.confirmed)}
        <div class="ios-group">
          <label class="ios-row"><span class="ios-row__k">归档人<span class="req">*</span></span><input class="ios-input" data-act="dlg-input" data-field="operator" value="${esc(d.operator)}" placeholder="填写姓名" autocomplete="off" data-k="ar-operator"></label>
          <label class="ios-row"><span class="ios-row__k">存放位置</span><input class="ios-input" data-act="dlg-input" data-field="location" value="${esc(d.location)}" placeholder="可选, 如 NAS 路径, 硬盘编号" autocomplete="off" data-k="ar-location"></label>
        </div>
        ${fieldError(e.operator)}${fieldError(e.form)}
      </form>`,
    foot: `<button type="button" class="btn btn--primary btn--block${busyAttr(d.busy)} data-act="dialog-ok" data-k="dlg-ok">${d.busy ? spin : ""}确认标记已归档</button>`,
  });
}

function smoothDialog(d) {
  const e = d.errors || {};
  const sigma = Number(d.sigma);
  return modal({
    title: "生成平滑版本 (上半身)",
    body: `<p class="modal__text">原录制 <span class="dp-code">${esc(d.id)}</span></p>
      <div class="dp-note" id="dlg-note">${icon("info")}<p>离线处理, 使用未来样本, 不能用于实时控制; 原始数据不变; 平滑会同时抑制快速动作, 请对比后再决定是否采用. 处理后的 <code>/joint_states</code> 和 <code>/action</code> 仍描述原始执行, 不是机器人对平滑目标的响应.</p></div>
      <form class="dp-form" data-act="dialog-form" novalidate>
        <div class="ios-group">
          <label class="ios-row"><span class="ios-row__k">sigma</span><input class="ios-input tnum" type="number" min="1" step="1" inputmode="numeric" data-act="dlg-input" data-field="sigma" value="${esc(d.sigma)}" data-k="sm-sigma" data-autofocus><span class="ios-unit">ms</span></label>
          <label class="ios-row"><span class="ios-row__k">gap</span><input class="ios-input tnum" type="number" min="1" step="1" inputmode="numeric" data-act="dlg-input" data-field="gap" value="${esc(d.gap)}" data-k="sm-gap"><span class="ios-unit">ms</span></label>
        </div>
        ${fieldError(e.sigma)}${fieldError(e.gap)}
      </form>
      <p class="help">输出到 <code>processed/${esc(d.id)}_upper_gaussian${sigma > 0 ? sigma : "…"}ms</code>, 只平滑腰部与双臂的跟踪参考. 完成后在原录制下方以派生子行展示.</p>
      ${fieldError(e.form)}`,
    describedby: "dlg-note",
    foot: `<button type="button" class="btn btn--primary btn--block${busyAttr(d.busy)} data-act="dialog-ok" data-k="dlg-ok">${d.busy ? spin : ""}开始生成</button>`,
  });
}

// ---------- 清理 ----------
function scopeStep(d) {
  const n = d.derivedIds.length || d.targets.length;
  const opts = d.scopes.map((s) => {
    const off = !s.available;
    const on = d.scope === s.id;
    return `<label class="dp-scope${on ? " is-on" : ""}${off ? " is-off" : ""}">
      <input type="radio" class="dp-radio" name="cl-scope" value="${s.id}" data-act="dlg-input" data-field="scope" data-k="cl-scope-${s.id}"${attr(on, "checked")}${attr(off, "disabled")}${attr(on, "data-autofocus")}>
      <span class="dp-scope__main"><b>${esc(s.label)}</b><span>${esc(s.desc)}</span></span>
      <span class="dp-scope__n tnum${off ? " muted" : ""}" title="${esc(s.reason || "")}">${off ? esc(s.reason || "不适用") : `可执行 ${s.available} / ${s.total} 段`}</span></label>`;
  }).join("");
  return modal({
    title: "清理 · 选择范围",
    body: `<p class="modal__text">已选 <b class="tnum">${n}</b> ${d.derivedIds.length ? "个派生版本" : "段录制"}: ${esc(d.targets.slice(0, 3).map(shortId).join(", "))}${d.targets.length > 3 ? " …" : ""}</p>
      <div class="dp-scopes" role="radiogroup" aria-label="清理范围">${opts}</div>
      <p class="help">下一步生成清理计划, 在确认页核对完整路径与风险后才会删除. 不符合条件的录制会被单独列出并自动排除.</p>
      ${fieldError(d.error)}`,
    foot: `<button type="button" class="btn btn--primary btn--block${busyAttr(d.busy)} data-act="dialog-ok" data-k="dlg-ok"${attr(!d.scope, "disabled")}>${d.busy ? spin : ""}生成清理计划</button>`,
  });
}

function confirmStep(d, now) {
  const p = d.plan;
  const acks = p.risks.filter((r) => r.requires_ack);
  const allAck = acks.every((r) => d.ack.includes(r.code));
  const textOk = d.confirmText === "删除";
  const ready = p.items.length && allAck && textOk;
  const left = Math.max(0, Math.round((p.expires_at - now) / 1000));
  const showItems = d.showItems ?? p.items.length <= 3;
  const items = p.items.map((i) => `<li><span class="dp-code">${esc(i.session_id)}</span><span class="tnum muted">${esc(i.bytes_text)}</span>
      <ul>${i.objects.map((o) => `<li><code>${esc(o.path)}</code><span class="tnum muted">${esc(o.bytes_text)}</span></li>`).join("")}</ul></li>`).join("");
  const risks = p.risks.map((r) => {
    if (!r.requires_ack) return `<div class="dp-risk is-fixed">${icon("lock", "ico--sm")}<span><b>${esc(r.message)}</b></span></div>`;
    const on = d.ack.includes(r.code);
    return `<label class="dp-risk is-${r.level}">
      <input type="checkbox" class="dp-check" data-act="dlg-ack" data-code="${r.code}" data-k="cl-ack-${r.code}"${attr(on, "checked")}>
      <span><b>${esc(r.ack)}</b><span>${esc(r.message)}: ${esc(r.session_ids.map(shortId).join(", "))}</span></span></label>`;
  }).join("");
  const blocked = p.blocked.length ? `<div class="dp-blocked"><h4>${icon("info", "ico--sm")}以下 ${p.blocked.length} 项不满足条件, 已自动排除</h4>
      <ul>${p.blocked.map((b) => `<li><span class="dp-code">${esc(b.session_id)}</span><span>${esc(b.reason)}</span></li>`).join("")}</ul></div>` : "";
  const body = p.items.length ? `
      <div class="dp-plan">
        <div><span>目标位置</span><b>${esc(p.target_location)}</b></div>
        <div><span>待删</span><b class="tnum">${p.items.length} ${p.scope === "processed" ? "个派生" : "段"}</b></div>
        <div><span>预计释放</span><b class="tnum">${esc(p.total_text)}</b></div>
        <div><span>计划有效期</span><b class="tnum${left < 60 ? " tone-err" : ""}">${left ? `至 ${esc(fmtClock(p.expires_at))}` : "已过期"}</b></div>
      </div>
      <button type="button" class="btn btn--link btn--sm" aria-expanded="${showItems}" data-act="dlg-toggle-items" data-k="cl-items">${showItems ? "收起" : "展开"}核对每段录制编号与完整路径 ${icon(showItems ? "chevron" : "chevronRight", "ico--sm")}</button>
      ${showItems ? `<ol class="dp-plan__items">${items}</ol>` : ""}
      ${blocked}
      <div class="dp-risks" role="group" aria-label="风险确认">${risks}</div>
      <p class="ios-list__head">输入"删除"两字以确认</p>
      <div class="ios-group"><label class="ios-row"><span class="ios-row__k">确认</span><input class="ios-input" data-act="dlg-input" data-field="confirmText" value="${esc(d.confirmText)}" autocomplete="off" spellcheck="false" data-k="cl-text" placeholder="删除"></label></div>
      ${fieldError(d.error)}` : `${blocked}<p class="modal__text">没有可执行的清理项, 磁盘不会改动.</p>${fieldError(d.error)}`;
  const hint = !p.items.length ? "" : !allAck ? "请逐项勾选风险确认" : !textOk ? "请输入\"删除\"" : "";
  return modal({
    title: `确认清理 · ${esc(p.scope_label)}`, role: "alertdialog", wide: true,
    body,
    foot: p.items.length ? `<button type="button" class="btn btn--danger-solid btn--block${busyAttr(d.busy)} data-act="dialog-ok" data-k="dlg-ok"${attr(!ready, "disabled")} title="${esc(hint)}">${d.busy ? spin : ""}删除 ${p.items.length} ${p.scope === "processed" ? "个派生" : "段"} (释放 ${esc(p.total_text)})</button>` : "",
  });
}

function runStep(d, job) {
  const items = job.items;
  const done = items.filter((i) => ["succeeded", "failed"].includes(i.state)).length;
  const finished = job.finishedAt != null;
  const ok = items.filter((i) => i.state === "succeeded").length;
  const bad = items.filter((i) => i.state === "failed");
  const list = `<ol class="dp-run">${items.map((i) => `<li class="is-${i.state}"><span class="dp-run__ico" aria-hidden="true">${i.state === "succeeded" ? icon("check", "ico--sm") : i.state === "failed" ? icon("close", "ico--sm") : i.state === "running" ? spin : ""}</span>
      <span class="dp-code">${esc(i.sessionId)}</span><span class="dp-run__st">${esc(i.state === "failed" ? `${i.error.problem}. ${i.error.next_step}` : i.state === "succeeded" ? "已删除" : i.state === "running" ? "删除中" : "等待")}</span></li>`).join("")}</ol>`;
  return modal({
    title: finished ? "清理结果" : "正在清理", dismissible: finished,
    body: finished
      ? `<p class="dp-result ${bad.length ? "tone-warn" : "tone-ok"}">${icon(bad.length ? "alert" : "okCircle")}<b>成功 ${ok} ${d.plan.scope === "processed" ? "个" : "段"}, 失败 ${bad.length} ${d.plan.scope === "processed" ? "个" : "段"}</b></p>
        ${bad.length ? `<p class="field-error">已删除项无法回滚, 请刷新列表核对.</p>` : ""}${list}`
      : `<p class="modal__text" role="status">正在逐项复核指纹并删除 <span class="tnum">${done}/${items.length}</span>. 已删除的项不会回滚.</p>${list}`,
    foot: finished ? `<button type="button" class="btn btn--primary btn--block" data-act="dialog-cancel" data-k="dlg-ok" data-autofocus>完成</button>` : "",
  });
}

export function renderDialog(d, backend) {
  if (!d) return "";
  if (d.type === "archive") return archiveDialog(d);
  if (d.type === "smooth") return smoothDialog(d);
  if (d.type === "cleanup") {
    if (d.step === "scope") return scopeStep(d);
    if (d.step === "confirm") return confirmStep(d, Date.now());
    const job = backend.job(d.jobId);
    return job ? runStep(d, job) : "";
  }
  return "";
}
