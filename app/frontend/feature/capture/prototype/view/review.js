import { attr, esc, icon, iosPopup, radioAttrs, spin } from "./markup.js";
import { panelHero, resItem, section, segTags, taskPanel, xlButton } from "./task-card.js";

const COMPLETIONS = ["成功", "失败", "中断"];

// 段验收的布局与单段采集流程一致 (按"操作发生在哪里"分区):
// - 标题栏右上角 "更多": 非主路径的处理方式 (稍后补记, 标记需重采; 异常形态为 仍然确认, 稍后补记).
// - 主按钮不可用时只在按钮提示中说明原因; 完成情况已标必填, 不另加提示行.
// - 底部 (.panel__foot): 只放一个主按钮, 占满整行. 正常形态为"确认, 准备下一段", 异常形态为"标记需重采".
// 保存结果与复原提示属于上一流程 (单段采集流程的录制分区与第 4 步), 这里不再重复.
function menuItem({ cmd, title, sub, reason = "" }) {
  return `<button type="button" class="menu__item" role="menuitem" tabindex="-1" data-act="review" data-cmd="${cmd}" data-k="rv-more-${cmd}"${attr(reason, "aria-disabled", "true")}>
    <b>${esc(title)}</b><span>${esc(reason || sub)}</span></button>`;
}

export function renderReview(v, form, menu) {
  const r = v.review;
  const f = form;
  const err = r.error;
  const canConfirm = !!f.completion;
  // 点击即反馈: 任一验收命令处理中时主按钮与"更多"都锁定, 处理中的那个转圈.
  const pending = r.pending;
  const needCompletion = "请先选择任务完成情况";
  const primary = err
    ? xlButton({ label: "标记需重采", lead: icon("refresh", "ico--lead"), busy: pending === "redo", disabled: !!pending, attrs: ` data-act="review" data-cmd="redo" data-k="rv-redo"` })
    : xlButton({
      label: "确认, 准备下一段", lead: icon("next", "ico--lead"), busy: pending === "accept", disabled: !canConfirm || !!pending,
      attrs: ` data-act="review" data-cmd="accept" data-k="rv-accept"${attr(!canConfirm, "title", needCompletion)}`,
    });
  const items = err
    ? [
      menuItem({ cmd: "accept", title: "仍然确认", sub: "判断本段可用时, 按正常段确认并准备下一段", reason: canConfirm ? "" : "先选择任务完成情况后可确认" }),
      menuItem({ cmd: "defer", title: "稍后补记", sub: "先进入下一段, 之后在数据页补填验收信息" }),
    ]
    : [
      menuItem({ cmd: "defer", title: "稍后补记", sub: "先进入下一段, 之后在数据页补填验收信息" }),
      menuItem({ cmd: "redo", title: "标记需重采", sub: "本段不计入有效数据, 批次条待重采 +1" }),
    ];
  const sidePending = pending && !(err ? pending === "redo" : pending === "accept");
  const more = `<div class="menu menu--down">
    <button type="button" class="head-btn" aria-haspopup="menu" aria-expanded="${menu === "rv-more"}" aria-label="更多处理方式" title="${sidePending ? "处理中" : "更多处理方式"}" data-act="ui" data-ui="menu" data-menu="rv-more" data-k="rv-more"${attr(!!pending, "disabled")}>${sidePending ? spin : icon("more")}</button>
    ${menu === "rv-more" && !pending ? `<div class="menu__pop" role="menu" aria-label="更多处理方式">${items.join("")}</div>` : ""}</div>`;
  // 自动核对: 时长 / 结果 / 完整性 / 缺失话题 为 2 × 2 图例, 通过为绿, 异常为红; 异常的原因与建议 (含缺失的话题名) 写在底部"最近操作", 卡内不重复.
  // 批次, 任务, 输入设备, 录制编号 等只读上下文统一在批次条展示, 这里不再重复.
  const tone = (cond) => (cond ? "ok" : "err");
  const missing = r.missingTopics.length;
  const auto = section({
    ico: "shield", title: "自动核对",
    aside: err ? `<span class="tag tag--err">有异常</span>` : `<span class="tag tag--ok">${icon("check", "ico--sm")}通过</span>`,
    body: `<div class="res-group rv-metrics">
        ${resItem("timer", "时长", `<b>${esc(r.durationText)}</b>`)}
        ${resItem("save", "结果", r.result === "saved" ? "已保存" : "不完整", { tone: tone(r.result === "saved"), sub: r.result === "saved" ? "saved" : "incomplete" })}
        ${resItem("database", "完整性", r.countsFinal ? "正常" : "未完成", { tone: tone(r.countsFinal) })}
        ${resItem("radio", "缺失话题", missing ? `${missing} 个` : "无", { tone: tone(!missing) })}
      </div>`,
  });
  // 人工补充: 与批次前检查的任务配置同一套 iOS 分组列表 (.ios-group / .ios-row), 标签列固定宽, 控件无边框嵌在行内.
  // 主组 (完成情况, 穿戴者) 在前, 补充组 (录制内标记, 标签, 备注) 在后.
  // 换了穿戴者: 与"更多 → 更换穿戴者"后果相同; 提醒 (提交后需重新标定并核对预览) 写入底部"最近操作", 卡内不另加提示行.
  const completion = `<div class="ios-seg" role="radiogroup" aria-labelledby="rv-completion-k" aria-required="true">
      ${COMPLETIONS.map((c, i) => `<button type="button" class="ios-seg__opt"${radioAttrs(f.completion === c, canConfirm ? f.completion === c : i === 0)} data-act="rv-completion" data-value="${c}" data-k="rv-c-${c}">${c}</button>`).join("")}</div>`;
  // 录制内标记与标签联动: 标签的初始选中来自录制内标记; 取消某个来源于标记的标签, 该标签的全部标记随之隐藏 (不计入提交),
  // 再次选中即按原时间点恢复. 不是来源于标记的标签只是普通多选, 不影响标记列表.
  const markTags = new Set(r.marks.map((m) => m.tag));
  const keptMarks = r.marks.filter((m) => f.tags.includes(m.tag));
  const marks = keptMarks.length
    ? `<div class="ios-row ios-row--top"><span class="ios-row__k">录制内标记</span>
        <ul class="rv-marks">${keptMarks.map((m) => `<li><span class="t">${esc(m.at)}</span><b>${esc(m.tag)}</b></li>`).join("")}</ul></div>`
    : "";
  const chipHint = (t) => {
    if (!markTags.has(t)) return "";
    const at = r.marks.filter((m) => m.tag === t).map((m) => m.at).join(", ");
    return ` title="${esc(f.tags.includes(t) ? `来自录制内标记 (${at}), 取消后该标记不计入` : `录制内标记 (${at}) 已移除, 选中可恢复`)}"`;
  };
  const wearer = iosPopup({
    id: "rv-wearer", field: "rv-wearer", value: f.wearer, options: r.wearers, open: menu === "rv-wearer",
    labelledby: "rv-wearer-k", disabled: !!pending,
  });
  const manual = section({
    ico: "clipboard", title: "人工补充",
    body: `<div class="rv-form"><div class="ios-group">
      <div class="ios-row"><span class="ios-row__k" id="rv-completion-k">完成情况<span class="req" aria-hidden="true">*</span></span>${completion}</div>
      <div class="ios-row"><span class="ios-row__k" id="rv-wearer-k">穿戴者</span>${wearer}</div>
    </div>
    <div class="ios-group">
      ${marks}
      <div class="ios-row ios-row--top"><span class="ios-row__k" id="rv-tags-k">标签</span>
        <div class="chips ios-chips" role="group" aria-labelledby="rv-tags-k" aria-description="常用标签, 可多选">${v.markTags.map((t) => `<button type="button" class="chip" aria-pressed="${f.tags.includes(t)}"${chipHint(t)} data-act="rv-tag" data-value="${esc(t)}" data-k="rv-t-${esc(t)}">${esc(t)}</button>`).join("")}</div></div>
      <div class="ios-row"><label class="ios-row__k" for="rv-note">备注</label>
        <input class="ios-input" id="rv-note" data-input="rv-note" data-k="rv-note" value="${esc(f.note)}" placeholder="可选, 补充说明" autocomplete="off"></div>
    </div></div>`,
  });
  return taskPanel({
    cls: `panel review${err ? " review--error" : ""}`, labelledby: "rv-title",
    head: panelHero({ id: "rv-title", title: "段验收", aside: `${segTags(r.seq, r.trial)}${more}` }),
    body: `${auto}${manual}`,
    foot: primary,
  });
}
