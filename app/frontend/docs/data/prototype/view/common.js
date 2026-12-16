// 列表行, 详情抽屉与质检页共用的渲染片段: 动作按钮, 更多菜单, 进度四格, 行内任务进度, 采集结论标签.
import { attr, esc, icon, tag } from "./dom.js";

/** 动作按钮. 不可用时 aria-disabled + title 写明原因 (保留可聚焦, 点击时把原因写入轻提示, 键盘与触屏也能读到). */
export function actionBtn(a, { id, cls = "btn--secondary", size = "btn--sm", k, extra = "" }) {
  if (!a) return "";
  const off = !a.enabled;
  const title = off ? a.disabled_reason : a.title || "";
  return `<button type="button" class="btn ${cls} ${size}" data-act="action" data-action="${esc(a.id)}" data-id="${esc(id)}"${attr(a.scope, "data-scope", a.scope)}${attr(off, "aria-disabled", "true")}${attr(title, "title", title)}${attr(off && a.diagnostic_target, "data-diag", a.diagnostic_target)} data-k="${esc(k)}"${extra}>${esc(a.label)}</button>`;
}

/** 主按钮: 品牌蓝实底; 无主按钮的置灰占位同样写明原因. */
export const primaryBtn = (a, id, k, size = "btn--sm") => actionBtn(a, { id, cls: a.placeholder ? "btn--secondary btn--placeholder" : "btn--primary", size, k });

/** "···" 更多菜单: 次要动作 + 不可用原因 (菜单项辅助文字). */
export function moreMenu(actions, { id, menuKey, open, label = "更多操作", text = "", itemExtra = "" }) {
  const items = actions.map((a) => `<button type="button" class="menu__item" role="menuitem" tabindex="-1" data-act="action" data-action="${esc(a.id)}" data-id="${esc(id)}"${itemExtra}${attr(!a.enabled, "aria-disabled", "true")}${attr(a.diagnostic_target && !a.enabled, "data-diag", a.diagnostic_target)} data-k="${esc(menuKey)}-${esc(a.id)}">
      <b>${esc(a.label)}</b>${!a.enabled && a.disabled_reason ? `<span>${esc(a.disabled_reason)}</span>` : ""}</button>`).join("");
  return `<div class="menu">
    <button type="button" class="${text ? "btn btn--secondary btn--sm" : "icon-btn icon-btn--more"}" aria-haspopup="menu" aria-expanded="${open}" aria-label="${esc(label)}" title="${esc(label)}" data-act="menu" data-menu="${esc(menuKey)}" data-k="${esc(menuKey)}">${text ? `${esc(text)} ${icon("chevron", "ico--sm")}` : icon("more")}</button>
    ${open ? `<div class="menu__pop" role="menu" aria-label="${esc(label)}">${items}</div>` : ""}
  </div>`;
}

/** 四格依次对应的步骤. 位置表示步骤 (列表头逐格标注), 颜色只表示该步的状态. */
export const CELL_STEPS = ["保存", "回传", "质检", "归档"];
/** 进度四格: 保存 → 回传 → 质检 → 归档. 每格附可读的状态文字 (屏幕阅读器与悬停). */
export function progressCells(cells) {
  const desc = cells.map((c, i) => `${CELL_STEPS[i]}: ${c.label}`).join("; ");
  return `<span class="dp-cells" role="img" aria-label="${esc(desc)}" title="${esc(desc)}">${cells.map((c) => {
    const w = c.state === "active" && c.progress != null ? ` style="--p:${Math.round(c.progress * 100)}%"` : "";
    return `<span class="dp-cell-seg is-${c.state}${c.tone ? ` tone-${c.tone}` : ""}"${w}></span>`;
  }).join("")}</span>`;
}

/** 列表头的进度列: 四个步骤名与下方四格逐格对齐. */
export const progressHead = () => `<span class="sr-only">进度: ${CELL_STEPS.join(", ")}</span><span class="dp-cells dp-cells--head" aria-hidden="true">${CELL_STEPS.map((n) => `<em>${n}</em>`).join("")}</span>`;

/** 行内任务进度: 进度条 + 阶段文字 + 取消. 替换主按钮位. */
export function inlineJob(job, id, k) {
  const pct = job.progress != null && job.state === "running" ? Math.round(job.progress * 100) : null;
  const cancel = job.cancellable ? `<button type="button" class="btn btn--secondary btn--sm" data-act="action" data-action="${job.kind === "transfer" ? "cancel_transfer" : "cancel_job"}" data-id="${esc(id)}" data-k="${esc(k)}-cancel">取消</button>` : "";
  return `<div class="dp-job${job.state === "waiting" ? " is-waiting" : ""}" role="status" aria-label="${esc(job.stageText)}">
    <div class="dp-job__main">
      <span class="dp-job__bar${pct == null ? " is-indeterminate" : ""}"><i style="width:${pct ?? 100}%"></i></span>
      <span class="dp-job__text tnum">${esc(job.kind === "replay_build" ? `生成回放 ${pct ?? 0}%` : job.stageText)}</span>
    </div>${cancel}</div>`;
}


/** 紧凑数据表. cols: 列名或 { label, num, title } (num 列右对齐等宽数字); rows: 每行单元格 HTML; rowCls: 行类名. */
export function compactTable(cols, rows, { cls = "", rowCls = () => "" } = {}) {
  const c = cols.map((x) => (typeof x === "string" ? { label: x } : x));
  const head = c.map((x) => `<th${x.num ? ' class="num"' : ""}${attr(x.title, "title", x.title)}>${esc(x.label)}</th>`).join("");
  const body = rows.map((r, i) => `<tr${attr(rowCls(i), "class", rowCls(i))}>${r.map((v, j) => `<td${c[j].num ? ' class="num tnum"' : ""}>${v}</td>`).join("")}</tr>`).join("");
  return `<table class="dp-table dp-table--compact${cls ? ` ${cls}` : ""}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

const OUTCOME_TONE = { 成功: "ok", 失败: "err", 中断: "warn", 待补记: "warn", 待验收: "primary", 无记录单: "neutral" };
/** 采集结论标签 (capture_outcome) + 现场判重采标记. */
export const outcomeTag = (outcome, fieldRedo = false) => `${tag(outcome, OUTCOME_TONE[outcome] || "neutral")}${fieldRedo ? ` ${tag("现场判重采")}` : ""}`;
