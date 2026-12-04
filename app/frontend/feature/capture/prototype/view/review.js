import { attr, esc, icon, spin } from "./markup.js";
import { panelHero, resItem, section, segTags, taskPanel, xlButton } from "./task-card.js";

export function renderReview(v, form) {
  const r = v.review;
  const f = form;
  const err = r.error;
  const rs = r.restore; // 机器人仍在跟随: 建议复原, 不锁定确认 / 补记 / 标记重采
  const canConfirm = !!f.completion;
  const lock = "";
  // 底部按钮与准备清单, 批次前检查, 单段采集流程同一样式 (btn--xl, 图标在文字左侧, 居中); 第一行为主按钮.
  const confirmBtn = xlButton({
    label: "确认, 准备下一段", lead: err ? "" : icon("next", "ico--lead"), kind: err ? "btn--secondary" : "btn--primary", disabled: !canConfirm,
    attrs: ` data-act="review" data-cmd="accept" data-k="rv-accept"${attr(!canConfirm, "aria-describedby", "rv-reason")}`,
  });
  const deferBtn = xlButton({ label: "稍后补记", kind: "btn--secondary", attrs: ` data-act="review" data-cmd="defer" data-k="rv-defer"${lock}` });
  const redoBtn = xlButton({ label: "标记需重采", lead: err ? icon("refresh", "ico--lead") : "", kind: err ? "btn--primary" : "btn--danger", attrs: ` data-act="review" data-cmd="redo" data-k="rv-redo"${lock}` });
  const restoreKeys = rs && rs.keys.length ? rs.keys.map((k) => `${k.dev} ${k.key}`).join(" / ") : "";
  const restoreCard = rs ? `<div class="rv-restore" role="note">${icon("alert", "ico--sm")}<div><p><b>机器人仍在跟随穿戴者</b></p><p class="help">停止录制不会停止跟随. 建议复原, 让下一段从站姿开始; 不影响本段验收.</p></div>
      <button type="button" class="btn btn--warn btn--sm${rs.busy ? " is-busy" : ""}" data-act="cmd" data-cmd="restore" data-k="rv-restore"${attr(!rs.enabled || rs.busy, "disabled")}${attr(restoreKeys, "title", restoreKeys && `快捷键: ${restoreKeys}`)}>${rs.busy ? spin : icon("undo", "ico--sm")}复原</button></div>` : "";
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
  const state = err
    ? `<div class="rv-state rv-state--error" role="alert"><span class="rv-state__ico">${icon("error")}</span><div><p><b>${esc(err.title)}</b> ${esc(err.reason)}</p><p class="help">${esc(err.advice)}</p></div></div>`
    : `<div class="rv-state"><span class="rv-state__ico">${icon("check")}</span><div><p><b>已保存</b> 自动核对通过</p><p class="help">选择任务完成情况后即可确认, 准备下一段.</p></div></div>`;
  const trial = r.trial && !err ? `<div class="rv-trial">${icon("info", "ico--sm")}<span>首段试采: 建议先回传并回放首段, 再继续正式采集. <button type="button" class="btn btn--link" style="font-size:12px" data-act="nav-closed" data-target="数据页的质检工作区">去质检</button> (非强制)</span></div>` : "";
  const reason = (text) => `<p class="reason" id="rv-reason" style="margin:0">${icon("info", "ico--sm")}${text}</p>`;
  return taskPanel({
    cls: `panel review${err ? " review--error" : ""}`, labelledby: "rv-title", footCls: "rv-actions",
    head: panelHero({ id: "rv-title", title: "段验收", aside: segTags(r.seq, r.trial) }),
    body: `${restoreCard}${state}${trial}${auto}${manual}`,
    foot: `${err ? redoBtn : confirmBtn}
      ${!canConfirm && !err ? reason("请选择任务完成情况") : ""}
      <div class="rv-actions__row">${err ? confirmBtn : deferBtn}${err ? deferBtn : redoBtn}</div>
      ${err && !canConfirm ? reason("确认前请选择任务完成情况") : ""}`,
  });
}
