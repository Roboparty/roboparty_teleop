import { attr, esc, icon, radioAttrs, spin } from "./markup.js";
import { panelHero, resItem, section, segTags, taskPanel, xlButton } from "./task-card.js";

const COMPLETIONS = ["成功", "失败", "中断"];

// 段验收的布局与单段采集流程一致 (按"操作发生在哪里"分区):
// - 标题栏右上角 "更多": 非主路径的处理方式 (稍后补记, 标记需重采; 异常形态为 仍然确认, 稍后补记);
//   若机器人仍在跟随或复原中, 「复原」也收进此菜单作为鼠标入口 (快捷键 X 始终保留).
// - 底部 (.panel__foot): 一个主按钮, 占满整行. 正常形态为"确认, 准备下一段", 异常形态为"标记需重采";
//   体验批次 (只含一段) 分别为"确认, 结束体验"与"标记需重采, 结束体验".
//   主按钮不可用时, 原因写在按钮上方一行 (控件级就近校验), 并用 aria-describedby 关联到按钮.
// - 步骤区内禁止弹出/插入复原提示框, 试采提示条等提示块: 相关状态提醒与建议统一写入底部"最近操作".
function menuItem({ act = "review", cmd, title, sub, reason = "", key = "", hint = "" }) {
  return `<button type="button" class="menu__item" role="menuitem" tabindex="-1" data-act="${act}" data-cmd="${cmd}" data-k="rv-more-${cmd}"${attr(reason, "aria-disabled", "true")}${attr(key, "aria-keyshortcuts", key)}${attr(hint, "title", hint)}>
    <b>${esc(title)}${key ? ` <kbd aria-hidden="true">${esc(key)}</kbd>` : ""}</b><span>${esc(reason || sub)}</span></button>`;
}

export function renderReview(v, form, menu) {
  const r = v.review;
  const f = form;
  const err = r.error;
  const canConfirm = !!f.completion;
  // 点击即反馈: 任一验收命令处理中时主按钮与"更多"都锁定, 处理中的那个转圈.
  const pending = r.pending;
  const blocked = !err && !canConfirm;
  const reason = blocked ? `<p class="reason" id="rv-reason">${icon("info", "ico--sm")}<span>请先选择任务完成情况</span></p>` : "";
  const primary = err
    ? xlButton({ label: r.trialBatch ? "标记需重采, 结束体验" : "标记需重采", lead: icon("refresh", "ico--lead"), busy: pending === "redo", disabled: !!pending, attrs: ` data-act="review" data-cmd="redo" data-k="rv-redo"` })
    : xlButton({
      label: r.trialBatch ? "确认, 结束体验" : "确认, 准备下一段", lead: icon("next", "ico--lead"), busy: pending === "accept", disabled: !canConfirm || !!pending,
      attrs: ` data-act="review" data-cmd="accept" data-k="rv-accept"${attr(blocked, "aria-describedby", "rv-reason")}`,
    });
  // 体验批次只含一段: 任一处理方式之后都结束体验 (打开结束批次向导), 说明文字随之改变.
  const next = r.trialBatch ? "结束体验" : "准备下一段";
  const deferSub = r.trialBatch ? "先结束体验, 之后在数据页补填验收信息" : "先进入下一段, 之后在数据页补填验收信息";
  const restoreItems = (r.robotFollowing || r.robotRestoring)
    ? [menuItem({
      act: "cmd",
      cmd: "restore",
      title: r.robotRestoring ? "复原中…" : "复原",
      sub: `让机器人回到站姿. ${v.restoreNote}`,
      reason: r.robotRestoring ? "机器人正在复原中, 请等待目标回到站姿" : "",
      key: "X",
      hint: v.restoreNote,
    })]
    : [];
  const items = [
    ...restoreItems,
    ...(err
      ? [
        menuItem({ cmd: "accept", title: "仍然确认", sub: `判断本段可用时, 按正常段确认并${next}`, reason: canConfirm ? "" : "先选择任务完成情况后可确认" }),
        menuItem({ cmd: "defer", title: "稍后补记", sub: deferSub }),
      ]
      : [
        menuItem({ cmd: "defer", title: "稍后补记", sub: deferSub }),
        menuItem({ cmd: "redo", title: "标记需重采", sub: r.trialBatch ? "本段不计入有效数据, 结束体验" : "本段不计入有效数据, 批次条待重采 +1" }),
      ]),
  ];
  const sidePending = pending && !(err ? pending === "redo" : pending === "accept");
  const more = `<div class="menu menu--down">
    <button type="button" class="head-btn" aria-haspopup="menu" aria-expanded="${menu === "rv-more"}" aria-label="更多处理方式" title="${sidePending ? "处理中" : "更多处理方式"}" data-act="ui" data-ui="menu" data-menu="rv-more" data-k="rv-more"${attr(!!pending, "disabled")}>${sidePending ? spin : icon("more")}</button>
    ${menu === "rv-more" && !pending ? `<div class="menu__pop" role="menu" aria-label="更多处理方式">${items.join("")}</div>` : ""}</div>`;
  // 自动核对: 时长 / 结果 / 完整性 / 缺失话题 为 2 × 2 图例, 通过为绿, 异常为红; 异常原因, 试采建议与复原提醒统一写入底部"最近操作", 卡内不重复.
  // 批次, 任务, 输入设备, 录制编号 等只读上下文统一在批次条展示, 这里不再重复.
  const tone = (cond) => (cond ? "ok" : "err");
  const missing = r.missingTopics.length;
  const auto = section({
    ico: "shield", title: "自动核对",
    aside: err ? `<span class="tag tag--err">有异常</span>` : `<span class="tag tag--ok">${icon("check", "ico--sm")}通过</span>`,
    body: `<div class="res-group rv-metrics">
        ${resItem("timer", "时长", `<b>${esc(r.durationText)}</b>`)}
        ${resItem("save", "结果", r.result === "saved" ? "已保存" : "不完整", { tone: tone(r.result === "saved") })}
        ${resItem("database", "完整性", r.countsFinal ? "正常" : "未完成", { tone: tone(r.countsFinal) })}
        ${resItem("radio", "缺失话题", missing ? `${missing} 个` : "无", { tone: tone(!missing) })}
      </div>`,
  });
  // 人工补充: 与批次前检查的任务配置同一套 iOS 分组列表 (.ios-group / .ios-row), 标签列固定宽, 控件无边框嵌在行内.
  // 主组 (完成情况, 穿戴者) 在前, 补充组 (录制内标记, 标签, 备注) 在后.
  // 穿戴者只读: 本段由谁穿戴已经确定. 穿戴者在批次前检查的任务配置中选定, 批次中途换人用单段采集流程的"更多 → 更换穿戴者".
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
  const manual = section({
    ico: "clipboard", title: "人工补充",
    body: `<div class="rv-form"><div class="ios-group">
      <div class="ios-row"><span class="ios-row__k" id="rv-completion-k">完成情况<span class="req" aria-hidden="true">*</span></span>${completion}</div>
      <div class="ios-row"><span class="ios-row__k">穿戴者</span><span class="ios-row__v" data-k="rv-wearer">${esc(r.wearer)}</span></div>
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
    foot: `${reason}${primary}`,
  });
}
