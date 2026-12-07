import { attr, esc, icon, iosPopup, radioAttrs } from "./markup.js";
import { panelHero, resItem, section, taskPanel, xlButton } from "./task-card.js";

export function renderPrecheck(v, draft, menu) {
  const p = v.precheck;
  const d = p.disk;
  const lowTone = d.low ? "warn" : "";
  const disk = section({
    ico: "hardDrive", title: "存储空间",
    aside: d.low ? `<span class="tag tag--warn">空间偏低</span>` : "",
    body: `<div class="res-group${d.low ? " is-warn" : ""}">
        ${resItem("cpu", "板端剩余", `<b>${d.board}</b> GB`, { tone: lowTone })}
        ${resItem("laptop", "本机剩余", `<b>${d.local}</b> GB`)}
        ${resItem("film", "约可再录", `<b>${d.segs}</b> 段`, { tone: lowTone })}
      </div>
      ${d.low ? `<div class="sec-alert">${icon("alert", "ico--sm")}<span>空间不足会导致保存不完整. 建议先回传并清理.</span><button type="button" class="btn btn--link" data-act="nav-closed" data-target="数据页">去数据页清理</button></div>` : ""}`,
  });
  // 历史数据: 与存储空间同样以指标卡呈现 (上一批次 | 未回传), 仅作信息展示: 不做状态着色, 也不提供操作入口 (回传在数据页进行).
  const o = p.old;
  const old = section({
    ico: "history", title: "历史数据",
    body: `<div class="res-group">
        ${resItem("folder", "上一批次", o ? `<span class="res__name">${esc(o.name)}</span>` : `<span class="muted">—</span>`)}
        ${resItem("cloudUpload", "未回传", `<b>${o ? o.pending : 0}</b> 段`)}
      </div>`,
  });
  const task = section({
    ico: "clipboard", title: "任务配置",
    body: taskForm(draft, !!p.applying, p, menu),
  });
  return taskPanel({
    cls: "panel panel--precheck", labelledby: "pc-title", attrs: ' tabindex="-1"',
    head: panelHero({ id: "pc-title", title: "批次前检查", tags: `<span class="tag">草稿</span>` }),
    body: `${disk}${old}${task}`,
    foot: xlButton({
      label: "开始本批次", lead: icon("play", "ico--fill"), busy: !!p.applying, disabled: !!p.applying,
      attrs: ' data-act="ui" data-ui="batch-start" data-k="pc-start"',
    }),
  });
}

// 任务配置: iOS 分组列表 (inset grouped). 圆角浅灰底, 行间细线缩进到标签左缘; 输入框无边框嵌在行内, 聚焦时整行描边.
// 主组 (任务名, 任务指令, 目标段数, 穿戴者) 在前, 补充组 (场景, 操作手, 单段上限, 备注) 在后, 全部常显;
// 穿戴者默认为刚完成标定的人. 选了别人时行尾提示"需重新标定": 开始本批次后回到准备清单重新标定并核对预览
// (与"更多 → 更换穿戴者"后果相同; 段验收中的穿戴者只读).
// 卡片高度固定, 内容超出时与准备清单一样在内容区上下滚动.
const HANDS = [
  { id: "left", name: "左手" },
  { id: "right", name: "右手" },
  { id: "both", name: "双手" },
];
// 校验错误 (errors: { task, target, maxSec }) 在出错的那一行下方就近显示, 输入框标 aria-invalid 并关联错误文字.
export function validatePrecheck(d) {
  const errors = {};
  if (!d.task.trim()) errors.task = "请填写任务名";
  const count = (v) => v.trim() === "" || /^\d+$/.test(v.trim());
  if (!count(d.target)) errors.target = "目标段数需为不小于 0 的整数, 留空为不限";
  if (!count(d.maxSec)) errors.maxSec = "单段上限需为不小于 0 的整数秒, 留空为不限";
  return errors;
}
// 出错字段按表单顺序, 用于提交后把焦点移到第一个错误.
export const PRECHECK_FIELDS = [["task", "pc-task"], ["target", "pc-target"], ["maxSec", "pc-maxsec"]];

function taskForm(d, off, p, menu) {
  const savedTask = p.task;
  const dis = attr(off, "disabled");
  const errors = d.errors || {};
  const errAttrs = (key, id, extraDesc = "") => {
    const desc = [errors[key] ? `${id}-err` : "", extraDesc].filter(Boolean).join(" ");
    return `${attr(errors[key], "aria-invalid", "true")}${attr(desc, "aria-describedby", desc)}`;
  };
  const errRow = (key, id) => errors[key] ? `<p class="ios-err" id="${id}-err">${icon("error", "ico--sm")}${esc(errors[key])}</p>` : "";
  const field = (id, label, input, { req = false, tail = "", key = "" } = {}) => `<div class="ios-row${key && errors[key] ? " is-invalid" : ""}">
      <label class="ios-row__k" for="${id}">${label}${req ? `<span class="req" aria-hidden="true">*</span>` : ""}</label>${input}${tail}</div>${key ? errRow(key, id) : ""}`;
  const text = (id, value, ph, extra = "") => `<input class="ios-input" id="${id}" data-k="${id}" data-input="${id}" value="${esc(value)}" placeholder="${esc(ph)}" autocomplete="off"${extra}${dis}>`;
  const num = (id, key, value, unit) => `<span class="ios-num"><input class="ios-input ios-input--num tnum" id="${id}" type="text" inputmode="numeric" pattern="[0-9]*" data-k="${id}" data-input="${id}" value="${esc(value)}" placeholder="不限"${errAttrs(key, id)}${dis}><span class="ios-num__unit">${unit}</span></span>`;
  const renamed = d.task.trim() && d.task.trim() !== savedTask;
  const rewear = d.wearer && d.wearer !== p.wearer;
  const wearer = iosPopup({
    id: "pc-wearer", field: "pc-wearer", value: d.wearer, options: p.wearers, open: menu === "pc-wearer",
    labelledby: "pc-wearer-k", describedby: rewear ? "pc-wearer-note" : "", disabled: off,
  });
  const hands = `<div class="ios-seg" role="radiogroup" aria-labelledby="pc-hands-k">${HANDS.map((h) => `<button type="button" class="ios-seg__opt"${radioAttrs(d.hands === h.id, d.hands === h.id)} data-act="ui" data-ui="pc-hands" data-value="${h.id}" data-k="pc-hands-${h.id}"${dis}>${h.name}</button>`).join("")}</div>`;
  return `<div class="ios-group">
      ${field("pc-task", "任务名", text("pc-task", d.task, "如 pick_cup", ` required aria-required="true" spellcheck="false"${errAttrs("task", "pc-task", renamed ? "pc-task-note" : "")}`), {
        req: true, key: "task",
        tail: renamed ? `<span class="ios-note" id="pc-task-note" title="更改任务名会在开始时重启遥操 (约 3 秒)">${icon("alert", "ico--sm")}将重启遥操</span>` : "",
      })}
      ${field("pc-instr", "任务指令", text("pc-instr", d.instruction, "一句话描述动作, 如: 把杯子放进托盘"))}
      ${field("pc-target", "目标段数", num("pc-target", "target", d.target, "段"), { key: "target" })}
      <div class="ios-row"><span class="ios-row__k" id="pc-wearer-k">穿戴者</span>${wearer}${rewear ? `<span class="ios-note" id="pc-wearer-note" title="开始本批次后需重新${esc(p.calibWord)}并核对预览">${icon("alert", "ico--sm")}需重新${esc(p.calibWord === "标定" ? "标定" : "校准")}</span>` : ""}</div>
    </div>
    <div class="pc-extra"><div class="ios-group">
      ${field("pc-scene", "场景", text("pc-scene", d.scene, "如 实验室 A · 桌面"))}
      <div class="ios-row"><span class="ios-row__k" id="pc-hands-k">操作手</span>${hands}</div>
      ${field("pc-maxsec", "单段上限", num("pc-maxsec", "maxSec", d.maxSec, "秒"), { key: "maxSec" })}
      ${field("pc-note", "备注", text("pc-note", d.note, "可选, 如物体摆放, 光照"))}
    </div></div>`;
}
