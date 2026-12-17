// 区域 1 概览条 与 区域 2 筛选 / 批量工具栏 (设计 §3.1, §3.2).
import { SUB_LABELS } from "../controller/state.js";
import { attr, countBadge, esc, icon, spin } from "./dom.js";

const SUBS = ["transfer", "qc", "deferred", "cleanup"];

// 存储: 采集页资源图例 (.res) — 图标块 + 名称 + 数值, 偏低时整项转为警告色.
function storageItem(name, ico, s, offline) {
  if (offline) {
    return `<div class="res is-idle" role="group" aria-label="${esc(name)}存储"><span class="res__ico">${icon(ico)}</span>
      <span class="res__txt"><span class="res__k">${esc(name)}剩余</span><span class="res__v">板端未连接
      <button type="button" class="btn btn--link btn--sm" data-act="diag" data-diag="robot_ssh" data-k="ov-diag">查看诊断</button></span></span></div>`;
  }
  return `<div class="res${s.low ? " is-warn" : ""}" role="group" aria-label="${esc(name)}存储" title="${esc(`${name}剩余 ${s.free_text} (${s.pct}%), 约可再录 ${s.segments} 段`)}"><span class="res__ico">${icon(ico)}</span>
    <span class="res__txt"><span class="res__k">${esc(name)}剩余${s.low ? " · 偏低" : ""}</span>
      <span class="res__v tnum"><b>${esc(s.free_text)}</b><span class="res__sub">约 ${s.segments} 段</span></span></span></div>`;
}

export function renderOverview(v, ui) {
  const p = ui.params;
  const low = v.storage.local.low || v.storage.robot.low;
  // 分项胶囊即筛选器 (采集页状态胶囊 .sb-pill): 选中态 (蓝色胶囊) 就是当前子筛选的唯一指示, 工具栏不再重复显示.
  // 存储偏低时"可清理"胶囊转为警告色, 代替单独的"清理建议"按钮 (二者筛选结果相同).
  const chips = SUBS.map((k) => {
    const on = p.tab === "pending" && p.subfilter === k;
    const hint = k === "cleanup" && low && !on;
    const n = v.counts[k];
    const title = on ? "再次点击取消筛选" : hint ? "存储空间偏低, 建议清理. 点击筛选出可清理的录制: 已归档且仍有副本, 或不合格且已记录原因" : `只看${SUB_LABELS[k]}`;
    return `<button type="button" class="sb-pill${on ? " is-primary" : hint ? " is-warn" : ""}" aria-pressed="${on}" data-act="subfilter" data-sub="${k}" data-k="ov-${k}" title="${esc(title)}">
      <span class="k">${SUB_LABELS[k]}</span>${countBadge(n, !n ? "" : hint ? "warn" : "primary")}</button>`;
  }).join("");
  const gate = v.recording_gate.active
    ? `<button type="button" class="sb-pill is-busy" data-act="goto-capture" data-k="ov-gate" title="录制期间不回传与清理, 避免占用链路和磁盘. 点击回到采集页"><span class="sb-dot" aria-hidden="true"></span>${v.recording_gate.state === "saving" ? "保存中" : "采集中"} · 暂不可回传与清理</button>`
    : "";
  return `<h2 class="bar-title">待办</h2>
    <div class="dp-ov__counts" role="group" aria-label="待办分项 (合计 ${v.counts.total}), 点击筛选">${chips}</div>
    ${gate}
    <span class="dp-ov__spacer" aria-hidden="true"></span>
    <div class="dp-ov__store">
      ${storageItem("本机", "laptop", v.storage.local, false)}
      ${storageItem("板端", "robot", v.storage.robot, !v.robot_online)}
    </div>`;
}

function noticeBar(n, ui) {
  const open = !!ui.noticeOpen[n.id];
  const failed = n.failed.length;
  const title = n.kind === "transfer" ? "回传完成" : "清理完成";
  const head = n.kind === "transfer" ? `${title}: 成功 ${n.succeeded}, 失败 ${failed}` : `${title}: 成功 ${n.succeeded} 段, 失败 ${failed} 段`;
  const extra = [...n.failed.map((f) => ({ ...f, kind: "失败" })), ...n.skipped.map((s) => ({ sessionId: s.sessionId, reason: s.reason, kind: "跳过" }))];
  const tone = failed ? "warn" : "ok";
  return `<div class="dp-notice is-${tone}" role="status">
    ${icon(failed ? "alert" : "okCircle")}
    <span class="dp-notice__text"><b>${esc(head)}</b>${n.skipped.length ? `<span class="muted">, 跳过 ${n.skipped.length} 段</span>` : ""}${n.kind === "cleanup" && failed ? `<span class="dp-notice__warn">已删除项无法回滚, 请刷新列表核对</span>` : ""}</span>
    ${extra.length ? `<button type="button" class="btn btn--link btn--sm" aria-expanded="${open}" data-act="notice-toggle" data-notice="${esc(n.id)}" data-k="nt-${esc(n.id)}">${open ? "收起" : "展开"}明细</button>` : ""}
    ${n.kind === "transfer" && failed ? `<button type="button" class="btn btn--secondary btn--sm" data-act="retry-failed" data-notice="${esc(n.id)}" data-k="nt-retry-${esc(n.id)}">重试失败项</button>` : ""}
    <button type="button" class="copy-btn" aria-label="关闭汇总" data-act="notice-dismiss" data-notice="${esc(n.id)}" data-k="nt-x-${esc(n.id)}">${icon("close", "ico--sm")}</button>
    ${open ? `<ul class="dp-notice__list">${extra.map((f) => `<li><span class="tag${f.kind === "失败" ? " tag--err" : ""}">${f.kind}</span><button type="button" class="btn btn--link btn--sm tnum" data-act="open" data-id="${esc(f.sessionId)}">${esc(f.sessionId)}</button><span>${esc(f.reason)}${f.next ? `. ${esc(f.next)}` : ""}</span></li>`).join("")}</ul>` : ""}
  </div>`;
}

export function renderToolbar(v, ui) {
  const p = ui.params;
  const tabs = [["pending", "待处理"], ["all", "全部"], ["abnormal", "异常"]].map(([id, label]) => {
    const on = p.tab === id;
    return `<button type="button" class="dp-tab${on ? " is-on" : ""}" role="tab" aria-selected="${on}" tabindex="${on ? 0 : -1}" data-act="tab" data-tab="${id}" data-k="tab-${id}">${label}${countBadge(v.tab_counts[id])}</button>`;
  }).join("");
  // 批次筛选: 采集页 iOS 弹出按钮 (.ios-pop) — 当前值 + 上下箭头, 点开为毛玻璃菜单, 当前项前打勾.
  const batchOpts = [["", "全部批次", ""], ...v.batches.map((b) => [b.id, b.name, `${b.task}${b.trial ? " · 体验" : ""}`]), ["__none__", "无记录单", "历史 / 命令行数据"]];
  const batchId = v.batches.find((b) => b.id === p.batch || b.name === p.batch)?.id || p.batch;
  const curBatch = batchOpts.find(([id]) => id === batchId) || batchOpts[0];
  const batchOpen = ui.menu === "tb-batch";
  const batchItems = batchOpts.map(([id, name, sub]) => {
    const on = id === curBatch[0];
    return `<button type="button" class="ios-menu__item" role="menuitemradio" aria-checked="${on}" tabindex="-1" data-act="batch-pick" data-batch="${esc(id)}" data-k="tb-batch-${esc(id || "all")}">
      <span class="ios-menu__check">${on ? icon("check") : ""}</span><span class="ios-menu__txt"><b>${esc(name)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</span></button>`;
  }).join("");
  const batchMenu = `<div class="menu ios-pop dp-batch">
      <button type="button" class="ios-pop__btn dp-batch__btn" aria-haspopup="menu" aria-expanded="${batchOpen}" data-act="menu" data-menu="tb-batch" data-k="tb-batch" title="批次筛选">
        <span class="dp-batch__k">批次</span><span class="ios-pop__v">${esc(curBatch[1])}</span>${icon("chevrons", "ios-pop__ico")}</button>
      ${batchOpen ? `<div class="menu__pop ios-menu" role="menu" aria-label="批次筛选">${batchItems}</div>` : ""}
    </div>`;
  const locs = [["all", "全部"], ["local", "仅本机"], ["remote", "仅板端"]].map(([id, label]) => {
    const on = p.location === id;
    return `<button type="button" class="ios-seg__opt" role="radio" aria-checked="${on}" tabindex="${on ? 0 : -1}" data-act="location" data-loc="${id}" data-k="loc-${id}">${label}</button>`;
  }).join("");
  const sel = ui.selection.size;
  const notices = v.notices.filter((n) => n.jobId !== ui.dialog?.jobId);
  return `<div class="dp-tb__row">
      <div class="dp-tabs" role="tablist" aria-label="数据范围">${tabs}</div>
      <span class="dp-tb__sep" aria-hidden="true"></span>
      ${batchMenu}
      <div class="ios-seg ios-seg--sm dp-loc" role="radiogroup" aria-label="位置">${locs}</div>
      <label class="dp-search">${icon("search", "ico--sm")}<span class="sr-only">搜索</span>
        <input type="search" class="input input--sm" placeholder="搜索编号 / 任务 / 批次 / 穿戴者 / 备注" value="${esc(p.q)}" data-act="search" data-k="tb-search" aria-keyshortcuts="/">
        <kbd aria-hidden="true">/</kbd></label>
      <span class="dp-tb__spacer" aria-hidden="true"></span>
      <button type="button" class="btn btn--secondary btn--sm${ui.refreshing ? " is-busy" : ""}" data-act="refresh" data-k="tb-refresh"${attr(ui.refreshing, "disabled")} title="重新扫描本机目录并重新读取板端清单">${ui.refreshing ? spin : icon("refresh", "ico--sm")}刷新</button>
      <button type="button" class="btn btn--secondary btn--sm" data-act="export" data-k="tb-export" title="下载当前筛选范围的记录单 (CSV, Excel 可直接打开)">${icon("download", "ico--sm")}导出 CSV</button>
    </div>
    <div class="dp-tb__row dp-tb__bulk" role="group" aria-label="批量操作">
      <span class="dp-bulk__count${sel ? " is-on" : ""}">${sel ? `已选 ${countBadge(sel)} 项` : "未选择"}</span>
      <button type="button" class="btn btn--secondary btn--sm" data-act="select-transfer" data-k="bk-all" title="仅勾选当前列表中待回传且允许回传的行">全选待回传</button>
      <button type="button" class="btn btn--primary btn--sm" data-act="bulk-transfer" data-k="bk-transfer"${attr(!sel, "disabled")}>回传选中</button>
      <button type="button" class="btn btn--secondary btn--sm" data-act="bulk-cleanup" data-k="bk-cleanup"${attr(!sel, "disabled")}>清理…</button>
      ${sel ? `<button type="button" class="btn btn--link btn--sm" data-act="select-none" data-k="bk-none">取消选择</button>` : ""}
      <span class="dp-tb__spacer" aria-hidden="true"></span>
      <span class="help">批量勾选严格不预选 · 逐段独立执行</span>
    </div>
    ${notices.length ? `<div class="dp-notices">${notices.map((n) => noticeBar(n, ui)).join("")}</div>` : ""}`;
}
