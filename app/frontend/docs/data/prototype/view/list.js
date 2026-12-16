// 区域 3 数据列表 (设计 §3.3): 一行一段, 只放关键元数据; 派生平滑版本作为缩进子行.
import { fmtBytes, fmtDur, fmtShort, fmtStart, shortId } from "../mock/format.js";
import { actionBtn, inlineJob, moreMenu, primaryBtn, progressCells, progressHead } from "./common.js";
import { attr, esc, icon, tag } from "./dom.js";

const HEAD = `<div class="dp-row dp-row--head" role="row">
  <div class="dp-c dp-c--sel" role="columnheader"><span class="sr-only">选择</span></div>
  <div class="dp-c" role="columnheader">录制编号 / 任务与批次</div>
  <div class="dp-c dp-c--meta" role="columnheader">关键元数据</div>
  <div class="dp-c dp-c--loc" role="columnheader">位置与校验</div>
  <div class="dp-c dp-c--prog" role="columnheader">${progressHead()}</div>
  <div class="dp-c dp-c--concl" role="columnheader">采集 / 质检结论</div>
  <div class="dp-c dp-c--act" role="columnheader">下一步操作</div>
</div>`;

export const listHead = () => HEAD;

function idCell(r, ui) {
  const copied = ui.copied === `id:${r.session_id}`;
  const tags = [r.trial && tag("体验", "neutral"), !r.has_sheet && tag("无记录单", "neutral"), r.flags.includes("field_redo") && tag("现场判重采", "neutral")].filter(Boolean).join("");
  const sub = r.batch_name ? `${esc(r.task_name || "—")} · ${esc(r.batch_name)}` : esc(r.task_name || "—");
  return `<div class="dp-c dp-c--id" role="cell">
    <div class="dp-l1"><span class="dp-id tnum" title="${esc(r.session_id)}">${esc(shortId(r.session_id))}</span>
      <button type="button" class="icon-btn icon-btn--xs${copied ? " is-done" : ""}" data-act="copy" data-text="${esc(r.session_id)}" data-copy-key="id:${esc(r.session_id)}" aria-label="复制录制编号 ${esc(r.session_id)}" title="${copied ? "已复制" : "复制完整编号"}" data-k="cp-${esc(r.session_id)}">${icon(copied ? "check" : "copy", "ico--sm")}</button></div>
    <div class="dp-l2"><span class="dp-ellip">${sub}</span>${tags}</div>
  </div>`;
}

function metaCell(r) {
  const form = r.ego_enabled == null ? null : r.ego_enabled ? "含 EGO" : "纯关节";
  // 输入设备在较窄窗口隐藏 (仍可在详情查看), 分隔点随字段一起隐藏.
  const sub = [
    r.wearer && `<span>${esc(r.wearer)}</span>`,
    r.device && `<span class="dp-hide-md">${esc(r.device)}</span>`,
    form && `<span>${form}</span>`,
    r.mark_count && `<span class="dp-warn-text">异常标记 ${r.mark_count}</span>`,
  ].filter(Boolean);
  return `<div class="dp-c dp-c--meta" role="cell">
    <div class="dp-l1 tnum">${esc(fmtStart(r.started_at))} · ${esc(fmtDur(r.duration_s))} · ${esc(fmtBytes(r.total_bytes))}</div>
    <div class="dp-l2 dp-dots">${sub.join("")}</div>
  </div>`;
}

function locCell(r) {
  const l = r.location;
  return `<div class="dp-c dp-c--loc" role="cell">
    <div class="dp-l1 tone-${l.tone}">${esc(l.main)}</div>
    <div class="dp-l2">${esc(l.sub || "")}</div>
  </div>`;
}

function progCell(r) {
  return `<div class="dp-c dp-c--prog" role="cell">
    <div class="dp-l1">${progressCells(r.progress_cells)}</div>
    <div class="dp-l2 tone-${r.stage_pill.tone}">${esc(r.stage_pill.text)}</div>
  </div>`;
}

function conclCell(r) {
  return `<div class="dp-c dp-c--concl" role="cell">
    <div class="dp-l1">${r.qc_text === "—" ? `<span class="muted">—</span>` : tag(r.qc_text, r.qc_tone)}</div>
    <div class="dp-l2${["待补记", "无记录单"].includes(r.capture_outcome) ? " dp-warn-text" : ""}">采集: ${esc(r.capture_outcome)}</div>
  </div>`;
}

function actCell(r, ui) {
  const id = r.session_id;
  const menuKey = `row-${id}`;
  const main = r.active_job ? inlineJob(r.active_job, id, `job-${id}`)
    : r.next_action ? primaryBtn(r.next_action, id, `pa-${id}`) : `<span class="dp-act__none muted">${r.stage === "gone" ? "无需操作" : "—"}</span>`;
  return `<div class="dp-c dp-c--act" role="cell">${main}${moreMenu(r.actions, { id, menuKey, open: ui.menu === menuKey })}</div>`;
}

export function rowHtml(r, ui) {
  const id = r.session_id;
  const sel = ui.selection.has(id);
  const active = ui.drawer?.id === id;
  const focus = ui.focusId === id;
  const selTitle = r.selectable_for_batch ? `选择 ${id}` : r.select_disabled_reason;
  return `<div class="dp-row${active ? " is-active" : ""}${sel ? " is-selected" : ""}${focus ? " is-focus" : ""}" role="row" aria-selected="${active}" data-act="row" data-id="${esc(id)}" tabindex="${focus ? 0 : -1}" data-k="row-${esc(id)}">
    <div class="dp-c dp-c--sel" role="cell"><input type="checkbox" class="dp-check" data-act="select" data-id="${esc(id)}" aria-label="${esc(selTitle)}" title="${esc(selTitle)}"${attr(sel, "checked")}${attr(!r.selectable_for_batch, "disabled")} data-k="sel-${esc(id)}"></div>
    ${idCell(r, ui)}${metaCell(r)}${locCell(r)}${progCell(r)}${conclCell(r)}${actCell(r, ui)}
  </div>`;
}

export function derivedRowHtml(d, ui) {
  const menuKey = `drv-${d.derived_id}`;
  const act = d.pending
    ? inlineJob({ kind: "smooth", state: "running", stageText: d.stageText, progress: d.progress, cancellable: true }, d.source_session_id, `drvjob-${d.derived_id}`)
    : `${actionBtn(d.actions[0], { id: d.source_session_id, k: `drv-view-${d.derived_id}`, extra: ` data-derived="${esc(d.derived_id)}"` })}${moreMenu(d.actions.slice(1), { id: d.source_session_id, menuKey, open: ui.menu === menuKey, label: "派生操作", itemExtra: ` data-derived="${esc(d.derived_id)}"` })}`;
  return `<div class="dp-row dp-row--derived${d.pending ? " is-pending" : ""}" role="row" data-act="row" data-id="${esc(d.source_session_id)}" data-section="derived" tabindex="-1">
    <div class="dp-c dp-c--sel" role="cell"></div>
    <div class="dp-c dp-c--id" role="cell"><div class="dp-l1">${icon("corner", "dp-drv__corner")}${tag("派生", "primary")}<span class="dp-ellip">${esc(d.label.replace("派生 · ", ""))}</span></div></div>
    <div class="dp-c dp-c--meta" role="cell"><div class="dp-l1 tnum dp-ellip" title="processed/${esc(d.derived_id)}">${d.pending ? "生成中…" : `${esc(shortId(d.source_session_id))}_…${esc(d.derived_id.slice(d.source_session_id.length + 1))} · ${esc(fmtBytes(d.bytes))}`}</div></div>
    <div class="dp-c dp-c--loc" role="cell"><div class="dp-l1 muted">本机派生${d.pending ? "" : ` · ${esc(fmtShort(d.created_at))}`}</div></div>
    <div class="dp-c dp-c--prog" role="cell"><span class="muted">—</span></div>
    <div class="dp-c dp-c--concl" role="cell"><span class="muted">—</span></div>
    <div class="dp-c dp-c--act" role="cell">${act}</div>
  </div>`;
}

export function emptyHtml(v, ui, filtered) {
  if (ui.params.tab === "pending" && !filtered) {
    return `<div class="dp-empty">${icon("okCircle", "ico--xl")}<h3>当前没有待处理数据</h3>
      <p class="help">待回传, 待质检, 待补记与可清理均已处理完.</p>
      <button type="button" class="btn btn--primary" data-act="tab" data-tab="all" data-k="empty-all">查看全部已录制数据</button></div>`;
  }
  return `<div class="dp-empty">${icon("search", "ico--xl")}<h3>没有符合筛选条件的录制</h3>
    <p class="help">${ui.params.tab === "abnormal" ? "当前没有异常录制." : "调整标签页, 批次, 位置或关键字后重试."}</p>
    ${filtered ? `<button type="button" class="btn btn--secondary" data-act="clear-filters" data-k="empty-clear">清除筛选</button>` : ""}</div>`;
}

// 图例只解释颜色; 四格对应哪一步由列表头逐格标注.
const swatch = (cls, text) => `<span class="dp-legend__i"><i class="dp-cell-seg ${cls}"></i>${text}</span>`;
export const LEGEND = `<div class="dp-legend" aria-hidden="true">
  <span class="dp-legend__k">进度四格 (保存 → 回传 → 质检 → 归档) 颜色:</span>
  ${swatch("is-done", "已完成")}
  ${swatch("is-active", "进行中")}
  ${swatch("is-done tone-warn", "完成但需留意 (未校验 / 有条件可用 / 回传中断)")}
  ${swatch("is-error", "异常 / 不合格")}
  ${swatch("is-pending", "未开始")}
  <span class="dp-legend__sep"></span>
  <span>深蓝主按钮始终代表该行的下一步: 回传 → 回放质检 → 标记已归档 → 清理…</span>
</div>`;
