import { attr, esc, icon, ICON, spin } from "./markup.js";
import { panelHero, resItem, section } from "./task-card.js";

export function renderPrecheck(v, draft) {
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
    body: taskForm(draft, !!p.applying, p.task),
  });
  return `<section class="card panel panel--precheck" aria-labelledby="pc-title" tabindex="-1">
    ${panelHero({ id: "pc-title", title: "批次前检查", tags: `<span class="tag tag--warn">草稿</span>` })}
    ${disk}${old}${task}
    <div class="panel__foot">
      <button type="button" class="btn btn--primary btn--xl btn--center${p.applying ? " is-busy" : ""}" data-act="ui" data-ui="batch-start" data-k="pc-start"${attr(p.applying, "disabled")}><span class="btn__label">${p.applying ? spin : `<svg class="ico ico--fill" viewBox="0 0 24 24" aria-hidden="true">${ICON.play}</svg>`}${p.applying ? "处理中…" : "开始本批次"}</span></button>
      ${p.applying ? `<p class="applying">${esc(p.applying)}</p>` : ""}
    </div>
  </section>`;
}

// 任务配置: iOS 分组列表 (inset grouped). 圆角浅灰底, 行间细线缩进到标签左缘; 输入框无边框嵌在行内, 聚焦时整行描边.
// 主组 (任务名, 任务指令, 目标段数) 始终显示, 保证小屏下卡片与准备清单等高, 页面不出现滚动.
// 补充组 (场景, 操作手, 单段上限, 备注) 放在卡片剩余空间里, 按可用高度逐行显示 (容器查询, 见 capture.css).
const HANDS = [
  { id: "left", name: "左手" },
  { id: "right", name: "右手" },
  { id: "both", name: "双手" },
];
function taskForm(d, off, savedTask) {
  const dis = attr(off, "disabled");
  const field = (id, label, input, { req = false, tail = "" } = {}) => `<div class="ios-row">
      <label class="ios-row__k" for="${id}">${label}${req ? `<span class="req" aria-hidden="true">*</span>` : ""}</label>${input}${tail}</div>`;
  const text = (id, value, ph, extra = "") => `<input class="ios-input" id="${id}" data-k="${id}" data-input="${id}" value="${esc(value)}" placeholder="${esc(ph)}" autocomplete="off"${extra}${dis}>`;
  const num = (id, value, unit) => `<span class="ios-num"><input class="ios-input ios-input--num tnum" id="${id}" type="number" min="0" inputmode="numeric" data-k="${id}" data-input="${id}" value="${esc(value)}" placeholder="不限"${dis}><span class="ios-num__unit">${unit}</span></span>`;
  const renamed = d.task.trim() && d.task.trim() !== savedTask;
  const hands = `<div class="ios-seg" role="radiogroup" aria-labelledby="pc-hands-k">${HANDS.map((h) => `<button type="button" class="ios-seg__opt" role="radio" aria-checked="${d.hands === h.id}" data-act="ui" data-ui="pc-hands" data-value="${h.id}" data-k="pc-hands-${h.id}"${dis}>${h.name}</button>`).join("")}</div>`;
  return `<div class="ios-group">
      ${field("pc-task", "任务名", text("pc-task", d.task, "如 pick_cup", ` required spellcheck="false"${attr(renamed, "aria-describedby", "pc-task-note")}`), {
        req: true,
        tail: renamed ? `<span class="ios-note" id="pc-task-note" title="更改任务名会在开始时重启遥操 (约 3 秒)">${icon("alert", "ico--sm")}将重启遥操</span>` : "",
      })}
      ${field("pc-instr", "任务指令", text("pc-instr", d.instruction, "一句话描述动作, 如: 把杯子放进托盘"))}
      ${field("pc-target", "目标段数", num("pc-target", d.target, "段"))}
    </div>
    <div class="pc-extra"><div class="ios-group">
      ${field("pc-scene", "场景", text("pc-scene", d.scene, "如 实验室 A · 桌面"))}
      <div class="ios-row"><span class="ios-row__k" id="pc-hands-k">操作手</span>${hands}</div>
      ${field("pc-maxsec", "单段上限", num("pc-maxsec", d.maxSec, "秒"))}
      ${field("pc-note", "备注", text("pc-note", d.note, "可选, 如物体摆放, 光照"))}
    </div></div>`;
}
