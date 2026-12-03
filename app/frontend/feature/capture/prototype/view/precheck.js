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
  // 历史数据: 与存储空间同样以指标卡呈现 (上一批次 | 未回传), 仅作信息展示不做状态着色; 操作放在卡片下方右对齐.
  const o = p.old;
  const old = section({
    ico: "history", title: "历史数据",
    body: `<div class="res-group">
        ${resItem("folder", "上一批次", o ? `<span class="res__name">${esc(o.name)}</span>` : `<span class="muted">—</span>`)}
        ${resItem("cloudUpload", "未回传", `<b>${o ? o.pending : 0}</b> 段`)}
      </div>
      ${o ? `<div class="sec-acts"><button type="button" class="btn btn--link btn--quiet" data-act="cmd" data-cmd="ignore_old" data-k="pc-ignore">忽略</button>
          <button type="button" class="btn btn--soft btn--sm" data-act="nav-closed" data-target="数据页">去回传${icon("chevronRight", "ico--sm")}</button></div>` : ""}`,
  });
  const task = section({
    ico: "clipboard", title: "任务配置",
    body: `<div class="form-row"><label class="form-k" for="pc-task">任务名</label>
        <div class="form-v"><input class="input" id="pc-task" required data-k="pc-task" data-input="pc-task" value="${esc(draft.task)}"${attr(p.applying, "disabled")}></div></div>
      <div class="form-row"><label class="form-k" for="pc-target">目标段数</label>
        <div class="form-v form-v--inline"><input class="input input--num tnum" id="pc-target" type="number" min="0" placeholder="可选" data-k="pc-target" data-input="pc-target" value="${esc(draft.target)}"${attr(p.applying, "disabled")}></div></div>`,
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
