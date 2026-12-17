/* 任务页 prototype 的渲染与交互. 只渲染 TasksMock 下发的视图, 不做业务判断 (design.md §1.4).
 * 卡片, 分区, 资源图例, iOS 分组, 主操作按钮的结构与采集页原型 (capture/prototype/view/task-card.js) 一致.
 * 普通脚本, 暴露 window.TasksView.mount(). */
(function () {
  "use strict";

  const B = () => window.TasksMock;

  // 图标: 与采集页原型同源 (Lucide, ISC 许可), 24 px 网格线性描边.
  const ICON = {
    check: '<path d="M20 6 9 17l-5-5"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    next: '<circle cx="12" cy="12" r="10"/><path d="m12 16 4-4-4-4"/><path d="M8 12h8"/>',
    lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    clipboard: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
    database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
    cloudUpload: '<path d="M12 13v8"/><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="m8 17 4-4 4 4"/>',
    film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
    flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>',
    timer: '<path d="M10 2h4"/><path d="m12 14 3-3"/><circle cx="12" cy="14" r="8"/>',
    mocap: '<circle cx="12" cy="4.5" r="2"/><path d="M12 7.5v6"/><path d="m6 9.5 6-1.5 6 1.5"/><path d="m8.5 21 3.5-7.5 3.5 7.5"/>',
    headset: '<path d="M3 9.5A2.5 2.5 0 0 1 5.5 7h13A2.5 2.5 0 0 1 21 9.5v5a2.5 2.5 0 0 1-2.5 2.5h-3.2l-1.8-2.4a1.9 1.9 0 0 0-3 0L8.7 17H5.5A2.5 2.5 0 0 1 3 14.5z"/>',
    chart: '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
    hand: '<path d="M18 11V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>',
    mapPin: '<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
    calendar: '<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>',
    fileText: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    paperclip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    video: '<path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/>',
    image: '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    hash: '<path d="M4 9h16"/><path d="M4 15h16"/><path d="M10 3 8 21"/><path d="M16 3l-2 18"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    okCircle: '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
  };
  const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICON[name]}</svg>`;
  const spin = '<span class="spin" aria-hidden="true"></span>';
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // 不可用但仍可聚焦 (同数据页 actionBtn): aria-disabled + title 写原因, 键盘与读屏都能读到; 处理中才用 disabled.
  const offAttrs = (reason) => (reason ? ` aria-disabled="true" title="${esc(reason)}"` : "");

  // ---- 与数据页 (data/prototype/view/dom.js countBadge) 相同的计数徽标 ----
  // 定宽 30 px, 超过 99 显示 "99+", 完整数值放在 title 与读屏文字里; 数字位数变化不挪动相邻控件.
  // tone: "" (中性灰) | "primary" (品牌蓝实底) | "warn" (警告实底).
  function countBadge(n, tone = "") {
    const cls = `dp-num tnum${tone ? ` dp-num--${tone}` : ""}`;
    if (n <= 99) return `<span class="${cls}">${n}</span>`;
    return `<span class="${cls}" title="${n}"><span aria-hidden="true">99+</span><span class="sr-only">${n}</span></span>`;
  }

  // ---- 与采集页 capture/prototype/view/task-card.js 相同的布局部件 (参数与结构一致) ----
  // 原型为普通脚本 (file:// 直接打开), 不能 import 采集页的 ES 模块, 因此在这里保留同构副本; 改动时两处同步.
  // 唯一差异: 标题层级高一级 (页面 h1 → 卡片 h2 → 分区 h3), 采集页为 h3 / h4.
  const panelHero = ({ id, title, tags = "", aside = "", sub = "", titleAttrs = "" }) => `<header class="panel-hero">
    <div class="panel-hero__row"><h2 class="card__title" id="${id}"${titleAttrs}>${title}</h2>${tags}${aside ? `<span class="spacer"></span>${aside}` : ""}</div>
    ${sub ? `<p class="panel-hero__sub">${sub}</p>` : ""}</header>`;
  const section = ({ ico, title, aside = "", body, cls = "" }) => `<section class="sec ${cls}">
    <header class="sec__head sec__head--solo"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span>
      <div class="sec__hd"><h3 class="sec__title">${title}</h3></div>${aside}</header>
    <div class="sec__body">${body}</div></section>`;
  // 资源图例. after: 图例右侧的行内操作 (如录制代号的复制按钮, 同批次条录制编号的 .bb-copy).
  const resItem = (ico, k, v, { tone = "", sub = "", title = "", after = "" } = {}) => `<div class="res${tone ? ` is-${tone}` : ""}"><span class="res__ico" aria-hidden="true">${icon(ico)}</span>
    <span class="res__txt"><span class="res__k">${k}</span><span class="res__v tnum"${title ? ` title="${esc(title)}"` : ""}>${v}${sub ? `<span class="res__sub">${esc(sub)}</span>` : ""}</span></span>${after}</div>`;
  // off: 不可用 (aria-disabled, 仍可聚焦); busy: 处理中 (disabled).
  const xlButton = ({ label, lead = "", kind = "btn--primary", busy = false, off = false, attrs = "" }) =>
    `<button type="button" class="btn ${kind} btn--xl btn--center${busy ? " is-busy" : ""}"${attrs}${busy ? " disabled" : off ? ' aria-disabled="true"' : ""}><span class="btn__label">${busy ? spin : lead}${label}</span></button>`;
  // 卡片 / 抽屉右上角的关闭: 与采集页 closeBtn 同为 30 px 圆形 .head-btn, 与 Esc 等效时标出 (Esc).
  const closeBtn = (attrs, label) => `<button type="button" class="head-btn" ${attrs} aria-label="${label} (Esc)" title="${label} (Esc)">${icon("close")}</button>`;

  const TAG_TONE = { brand: "tag--primary", warn: "tag--warn", ok: "tag--ok", err: "tag--err", neutral: "" };
  const tagHtml = (f) => `<span class="tag ${TAG_TONE[f.tone] || ""}">${esc(f.label)}</span>`;

  const TABS = [
    { id: "todo", label: "待采集" },
    { id: "done", label: "已完成" },
    { id: "all", label: "全部" },
  ];

  // 概览条的状态筛选 (design.md §4.1): 与标签页, 搜索叠加, 计数按任务计, 与筛选后的卡片数一致.
  const FILTERS = [
    { id: "due_soon", label: "今明截止", count: "dueSoon", title: "今天或明天截止, 仍待采集的任务" },
    { id: "overdue", label: "已逾期", count: "overdue", title: "已过截止日期, 仍待采集的任务" },
    { id: "report", label: "待上报", count: "reportTasks" },
  ];
  const filterOf = (id) => FILTERS.find((f) => f.id === id) || null;
  const hasFlag = (c, id) => c.flags.some((f) => f.id === id);

  const ui = { tab: "todo", filter: null, query: "", selected: null, busy: null, error: null, drawer: false, copied: false, route: null };

  let els;
  let onNavigate;
  const drawerMedia = matchMedia("(max-width: 1100px)");
  const narrow = () => drawerMedia.matches;

  // 与采集页一样按区域更新. 同一任务刷新时保留阅读位置, 换任务时从头开始.
  const rendered = new WeakMap();
  function patch(root, html, context = "") {
    const previous = rendered.get(root);
    const same = previous?.context === context;
    if (same && previous.html === html) return false;
    const active = document.activeElement;
    const hadFocus = active && root.contains(active);
    const key = hadFocus && same && active.dataset.k;
    const selection = key && active.id === "tk-search" ? [active.selectionStart, active.selectionEnd] : null;
    const top = same && root.querySelector(".panel__body")?.scrollTop;
    const left = same && root.querySelector(".tk-table-wrap")?.scrollLeft;
    rendered.set(root, { html, context });
    root.innerHTML = html;
    const nextBody = top && root.querySelector(".panel__body");
    if (nextBody) nextBody.scrollTop = top;
    const nextTable = left && root.querySelector(".tk-table-wrap");
    if (nextTable) nextTable.scrollLeft = left;
    if (hadFocus) {
      let next = key && root.querySelector(`[data-k="${CSS.escape(key)}"]:not(:disabled)`);
      if (!next && root === els.detail) next = root.querySelector("#tk-detail-title");
      if (!next && root === els.list) next = root.querySelector(".tk-item.is-selected") || root.querySelector("#tk-search");
      next?.focus({ preventScroll: true });
      if (selection && next?.id === "tk-search") next.setSelectionRange(...selection);
    }
    return true;
  }

  // ---------------------------------------------------------------- 路由辅助

  function routeTaskId() {
    const m = location.hash.match(/^#\/tasks\/([^/?#]+)/);
    return m ? decodeURIComponent(m[1]) : null;
  }

  const filtered = (items) => (ui.filter ? items.filter((c) => hasFlag(c, ui.filter)) : items);

  function visible(list) {
    const q = ui.query.trim().toLowerCase();
    const items = filtered(list.tabs[ui.tab]);
    return q ? items.filter((c) => c.searchText.includes(q)) : items;
  }

  // 只有外部导航才优先采用 URL. 搜索、筛选与推送刷新按当前结果维护选中项.
  function resolveSelection(items, all) {
    const fromRoute = routeTaskId();
    if (location.hash !== ui.route && fromRoute && all.some((c) => c.id === fromRoute)) {
      cancelPendingSearch("");
      if (ui.filter && !hasFlag(all.find((c) => c.id === fromRoute), ui.filter)) ui.filter = null;
      if (!all.find((c) => c.id === fromRoute && c.tab === ui.tab) && ui.tab !== "all") ui.tab = "all";
      ui.selected = fromRoute;
      ui.drawer = narrow();
      return;
    }
    if (ui.selected && items.some((c) => c.id === ui.selected)) return;
    ui.selected = items.length ? items[0].id : null;
  }

  function syncUrl() {
    const target = ui.selected ? `#/tasks/${encodeURIComponent(ui.selected)}` : "#/tasks";
    if (location.hash !== target) history.replaceState(null, "", target);
    ui.route = target;
  }

  // ---------------------------------------------------------------- 顶部栏: 连接, 只读观看, 模拟模式 (同数据页 headerStatus)
  // 任务平台账号不在顶部栏显示 (design.md §8.1): 顶部栏的账号入口属于登录模块, 原型不模拟.

  function renderHeader(sum) {
    const parts = [];
    if (!sum.connected) parts.push('<span class="operator-pill" role="status">后端连接中断<span class="operator-pill__detail">, 正在重连…</span></span>');
    if (!sum.operator) {
      parts.push(`<span class="operator-pill" role="status" title="只读观看 (另一窗口持有操作权)">只读观看<span class="operator-pill__detail"> (另一窗口持有操作权)</span>
        <button type="button" class="operator-btn" data-act="claim" data-k="claim">接管操作</button></span>`);
    }
    if (sum.account?.mock) parts.push('<span class="mock-badge" title="任务平台尚未接入, 使用模拟任务平台与模拟账号">模拟模式</span>');
    patch(els.header, parts.join(""));
  }

  // ---------------------------------------------------------------- 概览条 (与采集页批次条同一布局栏)

  const SYNC_TONE = { ok: "is-ok", warn: "is-warn", err: "is-err", muted: "" };

  function renderSummary(sum) {
    const c = sum.counts;
    const s = sum.sync;
    if (!sum.account) {
      patch(els.summary, `<h1 class="bb-title">我的任务</h1><span class="bb-spacer"></span>
        <span class="sb-pill"><span class="sb-dot" aria-hidden="true"></span><span class="v">未登录</span></span>`);
      return;
    }
    // 状态筛选与数据页待办栏相同 (data/design.md §3.1): 状态胶囊 .sb-pill + 次文字名称 + 定宽计数徽标.
    // 三项始终显示 (为 0 时徽标转中性灰), 数量变化不挪动位置; 选中为蓝色胶囊 (is-primary), 再点一次取消.
    // 只在需要留意时转为橙色胶囊 + 警告实底徽标: 已逾期, 以及有上报失败或被拒收的待上报.
    const reportTitle = c.reportIssue
      ? `${c.reportTasks} 个任务共 ${c.pendingBatches} 批未上报, 其中有上报失败或被平台拒收`
      : `${c.reportTasks} 个任务共 ${c.pendingBatches} 批排队上报任务平台`;
    const items = FILTERS.map((f) => {
      const on = ui.filter === f.id;
      const n = c[f.count];
      const warn = !on && n > 0 && (f.id === "overdue" || (f.id === "report" && c.reportIssue));
      const title = `${f.id === "report" ? reportTitle : f.title}. ${on ? "再次点击取消筛选" : "点击只看这些任务"}`;
      return `<button type="button" class="sb-pill${on ? " is-primary" : warn ? " is-warn" : ""}" data-act="filter" data-flag="${f.id}" data-k="filter-${f.id}" aria-pressed="${on}" title="${esc(title)}">
        <span class="k">${f.label}</span>${countBadge(n, !n ? "" : warn ? "warn" : "primary")}</button>`;
    });
    const syncing = s.state === "syncing";
    patch(els.summary, `
      <h1 class="bb-title">我的任务</h1>
      <span class="tk-filters" role="group" aria-label="按状态筛选任务">${items.join("")}</span>
      <span class="bb-spacer"></span>
      <span class="tk-sync">
        <span class="sb-pill ${syncing ? "is-busy" : SYNC_TONE[s.tone] || ""}" ${syncing ? 'tabindex="-1" data-k="sync"' : ""} title="${esc(s.title)}"><span class="sb-dot" aria-hidden="true"></span><span class="v">${esc(s.text)}</span></span>
        <button class="btn btn--secondary btn--sm${syncing ? " is-busy" : ""}" type="button" data-act="sync" ${syncing ? "disabled" : 'data-k="sync"'} title="立即从任务平台同步">${syncing ? spin : icon("refresh", "ico--sm")}同步</button>
      </span>`);
  }

  // ---------------------------------------------------------------- 左栏: 任务列表

  function progressBar(c) {
    const p = c.progress;
    const pct = (n) => `${Math.min(100, (n / c.target) * 100)}%`;
    const tone = c.status.id === "completed" ? "ok" : c.status.id === "paused" || c.status.id === "cancelled" ? "idle" : "";
    const settled = Math.min(p.settled, c.target);
    return `<span class="tk-pbar${tone ? ` tk-pbar--${tone}` : ""}" aria-hidden="true">
      <span class="tk-pbar__fill" style="width:${pct(settled)}"></span>
      ${p.current ? `<span class="tk-pbar__cur" style="left:${pct(settled)};width:${pct(Math.min(p.current, c.target - settled))}"></span>` : ""}
    </span>`;
  }

  function itemHtml(c) {
    const sel = c.id === ui.selected;
    const meta = [`<span class="res__code">${esc(c.code)}</span>`];
    if (c.due) meta.push(`<span class="${c.due.overdue ? "tk-warn-text" : ""}">截止 ${esc(c.due.short)}</span>`);
    meta.push(`<span>${esc(c.assignedBy)}分配</span>`);
    const p = c.progress;
    const nums = c.status.id === "completed"
      ? `<span class="tnum">${p.done} / ${c.target} 段</span>`
      : `<span class="tnum">${p.done} / ${c.target} 段</span> · 剩余 <span class="tnum">${p.remaining}</span>`;
    const muted = ["paused", "cancelled", "completed"].includes(c.status.id);
    return `<li class="tk-item${sel ? " is-selected" : ""}${muted ? " is-muted" : ""}" role="option" id="opt-${esc(c.id)}"
          aria-selected="${sel}" tabindex="${sel ? 0 : -1}" data-act="pick" data-id="${esc(c.id)}" ${sel ? 'data-k="selected"' : ""}>
        <div class="tk-item__row"><span class="tk-item__title" title="${esc(c.title)}">${esc(c.title)}</span><span class="tk-item__tags">${c.flags.slice(0, 2).map(tagHtml).join("")}</span></div>
        <div class="tk-item__meta">${meta.join('<span aria-hidden="true">·</span>')}</div>
        <div class="tk-item__progress">${progressBar(c)}<span class="tk-item__nums">${nums}</span></div>
        <span class="sr-only">${esc(c.status.label)}</span>
      </li>`;
  }

  // 空状态与数据页 (.dp-empty) 相同: 32 px 线性图标 + 18 px / 600 标题 + 说明 + 操作按钮.
  function emptyHtml({ ico, title, help, actions = "" }) {
    return `<div class="tk-empty">${ico ? icon(ico, "ico--xl") : ""}<h3>${title}</h3>${help ? `<p class="help">${help}</p>` : ""}${actions ? `<div class="tk-empty__acts">${actions}</div>` : ""}</div>`;
  }

  function trialButton(sum) {
    const reason = !sum.connected ? "后端连接中断, 正在重连…" : !sum.operator ? "只读观看: 接管操作后可体验一段" : sum.batch.state !== "draft" ? "请先结束当前批次" : "";
    const busy = ui.busy === "trial";
    return `<button class="btn btn--secondary${busy ? " is-busy" : ""}" type="button" data-act="trial" data-k="trial"${ui.busy ? " disabled" : offAttrs(reason)}>${busy ? spin : ""}体验一段</button>`;
  }

  function renderList(list, items, sum) {
    if (!sum.account) {
      patch(els.list, `${panelHero({ id: "tk-list-title", title: "任务列表" })}<div class="panel__body">${emptyHtml({
        ico: "user", title: "未登录, 无法获取分配给你的任务",
        help: "登录由账号平台提供, 平台接入后在这里登录. 现场采集不依赖登录, 可以先体验一段.",
        actions: `<button class="btn btn--primary" type="button" data-act="login" data-k="login"${offAttrs("账号平台尚未接入")}>登录</button>${trialButton(sum)}`,
      })}</div>`);
      return;
    }
    // 标签页与数据页相同 (.dp-tab): 切换整张列表的范围, 选中为品牌蓝文字 + 底部 3 px 下划线, 计数用定宽徽标 (随状态筛选变化).
    const tabs = TABS.map((t) => {
      const on = ui.tab === t.id;
      return `<button type="button" class="dp-tab${on ? " is-on" : ""}" role="tab" aria-selected="${on}" tabindex="${on ? 0 : -1}" data-act="tab" data-tab="${t.id}" data-k="tab-${t.id}">${t.label}${countBadge(filtered(list.tabs[t.id]).length)}</button>`;
    }).join("");
    const q = ui.query.trim();
    let body;
    const f = filterOf(ui.filter);
    if (!items.length) {
      // 同数据页: 一个 "清除筛选" 次按钮同时清除搜索与状态筛选 (标签页不变).
      const tabLabel = TABS.find((t) => t.id === ui.tab).label;
      body = q || f
        ? emptyHtml({ ico: "search", title: q ? `没有匹配 "${esc(q)}" 的${f ? f.label : ""}任务` : `"${tabLabel}" 中没有${f.label}的任务`,
          help: "调整标签页, 状态筛选或关键字后重试.",
          actions: '<button class="btn btn--secondary" type="button" data-act="clear-filters" data-k="clear-filters">清除筛选</button>' })
        : emptyHtml({ ico: ui.tab === "done" ? "inbox" : "okCircle", title: ui.tab === "done" ? "还没有已完成的任务" : "暂无待采集任务",
          help: "新任务由采集负责人在任务平台分配, 同步后显示在这里.",
          actions: narrow() && ui.tab === "todo" ? trialButton(sum) : "" });
    } else {
      body = `<ul class="tk-list" role="listbox" aria-label="${f ? `任务 (筛选: ${f.label})` : "任务"}" aria-activedescendant="opt-${esc(ui.selected || "")}">${items.map(itemHtml).join("")}</ul>`;
    }
    const query = searchTimer ? (els.list.querySelector("#tk-search")?.value ?? ui.query) : ui.query;
    const changed = patch(els.list, `
      <header class="panel-hero tk-listhead">
        <div class="panel-hero__row"><h2 class="card__title" id="tk-list-title">任务列表</h2><span class="help">按先做哪个排序 · 点击查看详情</span></div>
        <label class="tk-search">${icon("search", "ico--sm")}<span class="sr-only">搜索任务</span>
          <input class="input input--sm" id="tk-search" data-k="search" type="search" placeholder="搜索任务名 / 代号 / 分配人" value="${esc(query)}" autocomplete="off" aria-keyshortcuts="/">
          <kbd aria-hidden="true">/</kbd></label>
        <div class="dp-tabs tk-tabs" role="tablist" aria-label="任务范围">${tabs}</div>
      </header>
      <div class="panel__body">${body}</div>`);
    const selEl = els.list.querySelector(".tk-item.is-selected");
    if (changed && selEl) selEl.scrollIntoView({ block: "nearest" });
  }

  // ---------------------------------------------------------------- 右栏: 任务详情

  // 上报状态与采集页的设备状态 (.dev__sub) 同一写法: 圆点 + 文字, 上报中为转圈.
  const REPORT_TONE = { ok: "is-ok", warn: "is-warn", err: "is-err", neutral: "" };

  function renderDetail(sum, items) {
    const d = ui.selected ? B().detail(ui.selected) : null;
    if (!sum.account || !d) {
      const trial = !narrow() && sum.account && !items.length && !ui.query.trim() && !ui.filter && ui.tab === "todo";
      patch(els.detail, `${panelHero({ id: "tk-detail-title", title: "任务详情", titleAttrs: ' tabindex="-1"' })}<div class="panel__body">${trial ? emptyHtml({
        ico: "film", title: "想熟悉流程, 可以先体验一段", help: "不绑定任务, 只录一段.",
        actions: trialButton(sum),
      }) : emptyHtml({ ico: "clipboard", title: sum.account ? "选择左侧的任务查看详情" : "登录后显示任务详情" })}</div>`);
      return;
    }
    const p = d.progress;
    const pr = d.primary;
    const err = ui.error && ui.error.taskId === d.id ? ui.error.text : null;
    const busy = ui.busy === "select";
    const reason = !pr.enabled && pr.reason ? pr.reason : err;

    // 标题区与采集页任务卡相同: 标题 + 状态标签, 不加说明句; 右上角只放圆形图标按钮 (抽屉的关闭).
    // 录制代号, 分配人, 分配时间放在任务要求图例中; 次要入口 (回到采集) 与主按钮并排放在底部.
    const statusTag = { label: d.status.label, tone: d.status.id === "completed" ? "ok" : "neutral" };
    const tags = [statusTag, ...d.flags.filter((f) => f.label !== d.status.label)].map(tagHtml).join("");
    const aside = ui.drawer ? closeBtn('data-act="close" data-k="close"', "关闭详情") : "";

    const progress = section({
      ico: "chart", title: "进度",
      aside: d.status.id === "completed" ? "" : `<span class="tag">剩余 ${p.remaining} 段</span>`,
      body: `<div class="tk-prog${d.status.id === "completed" ? " is-ok" : ""}"><span class="tk-prog__n tnum">已完成 <b>${p.done}</b> / ${d.target} 段</span>${progressBar(d)}</div>
        <div class="res-group">
          ${resItem("database", d.progressLabels.platform, `<b>${p.platform}</b> 段`)}
          ${resItem("cloudUpload", d.progressLabels.pending, `<b>${p.pending}</b> 段`, { tone: p.pending ? "warn" : "" })}
          ${resItem("film", "当前批次", `<b>${p.current}</b> 段`)}
          ${p.rejected ? resItem("alert", "上报未成功", `<b>${p.rejected}</b> 段`, { tone: "err" }) : ""}
        </div>
        <p class="help">${esc(d.progressHelp)}</p>`,
    });

    // 录制代号: 等宽字 + 复制按钮, 与批次条录制编号相同.
    const copyBtn = `<button class="bb-copy" type="button" data-act="copy" data-k="copy" data-code="${esc(d.code)}" title="${ui.copied ? "已复制" : "复制录制代号"}" aria-label="复制录制代号">${icon(ui.copied ? "check" : "copy", "ico--sm")}</button>`;
    const reqItems = d.req.map((r) => r.code
      ? resItem(r.ico, r.k, `<span class="res__code">${esc(r.v)}</span>`, { title: r.v, after: copyBtn })
      : resItem(r.ico, r.k, esc(r.v), { tone: r.tone, sub: r.sub, title: r.v }));
    // 缓存超过 24 小时: 分区图标转警告色, 右侧标签说明 (同采集页录制分区的 "状态未知").
    const req = section({
      ico: "clipboard", title: "任务要求", cls: d.stale ? "is-stale" : "",
      aside: d.stale ? '<span class="tag tag--warn" title="任务信息超过 24 小时未更新, 要求可能已在平台修改. 请尽快恢复网络或联系采集负责人确认.">可能已更新</span>' : "",
      body: `<div class="res-group tk-res-3">${reqItems.join("")}</div>`,
    });

    const instr = section({ ico: "fileText", title: "任务指令", body: `<div class="ios-group tk-text">${esc(d.instruction)}</div>` });

    const refs = d.refs.length ? section({
      ico: "paperclip", title: "参考资料",
      body: `<div class="ios-group">${d.refs.map((r) => `<a class="ios-row tk-ref${d.refsOffline ? " is-disabled" : ""}" href="#" data-act="ref" data-k="ref-${esc(r.name)}" ${d.refsOffline ? 'aria-disabled="true" title="离线, 恢复网络后可打开"' : 'title="在新标签页打开 (原型无真实链接)"'}>
          ${icon(r.kind === "video" ? "video" : r.kind === "image" ? "image" : "fileText")}<span class="tk-ref__name">${esc(r.name)}</span><span class="ios-hint">${esc(r.host)}</span></a>`).join("")}</div>`,
    }) : "";

    const note = d.note ? section({ ico: "message", title: "备注", body: `<div class="ios-group tk-text">${esc(d.note)}</div>` }) : "";

    const rows = d.rows.length ? `<div class="ios-group tk-table-wrap"><table class="tk-table">
        <thead><tr><th>批次</th><th>开始时间</th><th>穿戴者</th><th class="num">有效段</th><th>上报状态</th><th><span class="sr-only">操作</span></th></tr></thead>
        <tbody>${d.rows.map((r) => {
          const rb = ui.busy === r.id;
          const rp = r.report;
          return `<tr>
            <td>${esc(r.name)}${r.current ? ' <span class="tag tag--primary">当前</span>' : ""}</td>
            <td class="tnum">${esc(r.date)}</td>
            <td>${esc(r.wearer)}</td>
            <td class="num tnum">${r.valid}${r.live ? ' <span class="help" style="display:inline">进行中</span>' : ""}</td>
            <td><span class="tk-report ${rb || rp.busy ? "is-busy" : REPORT_TONE[rp.tone]}"${rp.title ? ` title="${esc(rp.title)}"` : ""}>${rb || rp.busy ? spin : '<span class="sb-dot" aria-hidden="true"></span>'}${esc(rb ? "上报中…" : rp.label)}</span></td>
            <td class="tk-table__act"><span class="tk-table__acts">
              ${r.retry ? `<button class="btn btn--secondary btn--sm" type="button" data-act="retry" data-id="${esc(r.id)}" data-k="retry-${esc(r.id)}"${ui.busy ? " disabled" : offAttrs(!sum.connected ? "后端连接中断, 正在重连…" : sum.operator ? "" : "只读观看: 接管操作后可重新上报")}>重新上报</button>` : ""}
              ${r.current ? "" : `<a class="btn btn--link" data-k="batch-${esc(r.id)}" href="#/data?batch=${encodeURIComponent(r.name)}">在数据页查看</a>`}
            </span></td></tr>`;
        }).join("")}</tbody></table></div>` : '<p class="help">本机还没有采集过这个任务.</p>';
    const records = section({ ico: "history", title: "本机采集记录", body: rows });

    // 底部与采集页单段采集流程相同: 主按钮文字始终是动作, 不可用时禁用并在上方写原因;
    // 有备选入口时两个 56 px 按钮并排 (flow-actions--pair), 次按钮在左, 主按钮在右且更宽.
    const primaryBtn = xlButton({ label: esc(pr.label), lead: icon("next", "ico--lead"), busy, off: !pr.enabled,
      attrs: ` data-act="primary" data-k="primary"${reason ? ` title="${esc(reason)}" aria-describedby="tk-primary-reason"` : ""}` });
    const secondaryBtn = pr.secondary ? xlButton({ label: esc(pr.secondary.label), kind: "btn--secondary", attrs: ' data-act="goto_capture" data-k="capture"' }) : "";
    patch(els.detail, `
      ${panelHero({ id: "tk-detail-title", title: esc(d.title), titleAttrs: ' tabindex="-1"', tags, aside })}
      <div class="panel__body" tabindex="0" data-k="reading">${progress}${req}${instr}${refs}${note}${records}</div>
      <footer class="panel__foot">
        ${reason ? `<p class="reason${err && pr.enabled ? " is-err" : ""}" id="tk-primary-reason">${icon(err && pr.enabled ? "alert" : "info", "ico--sm")}<span>${esc(reason)}</span></p>` : ""}
        <div class="flow-actions${secondaryBtn ? " flow-actions--pair" : ""}">${secondaryBtn}${primaryBtn}</div>
      </footer>`, d.id);
  }

  // ---------------------------------------------------------------- 采集 / 数据 / 设置 占位页

  function renderPlaceholder(page, sum) {
    const row = (k, v) => `<div class="ios-row"><span class="ios-row__k">${k}</span><span class="ios-row__v" style="color:var(--rp-text)">${v}</span></div>`;
    if (page === "capture") {
      const b = sum.batch;
      const t = b.task;
      const stateLabel = { draft: "草稿", open: "进行中", ending: "收尾中" }[b.state] || b.state;
      const HANDS = { both: "双手", left: "左手", right: "右手" };
      const log = sum.captureLog.length ? `<div class="ios-group tk-log">${sum.captureLog.map((l) => `
          <div class="ios-row tk-log__row--${l.level}"><span class="tnum">${esc(l.time)}</span><span class="tk-log__lv">${{ info: "信息", ok: "成功", warn: "警告", error: "错误" }[l.level]}</span><span class="muted">${esc(l.source)}</span><span>${esc(l.text)}</span></div>`).join("")}</div>`
        : '<p class="help">暂无记录.</p>';
      els.placeholder.innerHTML = `<section class="card panel panel--task tk-ph">
        ${panelHero({ id: "ph-title", title: "采集页", tags: '<span class="tag">原型占位</span>', sub: "任务原型只模拟 \"去采集\" 之后采集页批次条与 \"最近操作\" 的变化; 完整采集流程见采集页原型, 两个原型不共享状态." })}
        ${section({ ico: "clipboard", title: "批次条", body: `<div class="ios-group">
          ${row("批次", `${esc(b.name)} <span class="tag">${esc(stateLabel)}</span>`)}
          ${row("任务", b.trial ? '体验一段 <span class="tag">体验</span>' : t ? `<a href="#/tasks/${encodeURIComponent(t.id)}">${esc(t.title)}</a> <span class="res__code">${esc(t.code)}</span>` : '<span class="muted">选择任务</span>')}
          ${t ? row("预填要求", `${esc(t.req.scene || "—")} · ${HANDS[t.req.hands]} · 单段上限 ${t.req.maxSec ? `${t.req.maxSec} 秒` : "不限"} <span class="ios-hint">来自任务</span>`) : ""}
        </div>` })}
        ${section({ ico: "history", title: "最近操作", body: log })}
        <footer class="panel__foot">
          <a class="btn btn--primary" href="../../capture/prototype/index.html" target="_blank" rel="noopener">打开采集页原型</a>
          <a class="btn btn--secondary" href="#/tasks">返回任务</a>
        </footer></section>`;
    } else {
      const batch = decodeURIComponent((location.hash.split("batch=")[1] || ""));
      els.placeholder.innerHTML = `<section class="card panel panel--task tk-ph">
        ${panelHero({ id: "ph-title", title: page === "data" ? "数据页" : "设置页", tags: '<span class="tag">原型未包含</span>',
          sub: page === "data" ? `数据页设计见 data/design.md. 从任务详情 "在数据页查看" 进入时携带批次筛选${batch ? `: ${esc(batch)}` : ""}.` : "设置页见 Part IV 4.6." })}
        <footer class="panel__foot"><a class="btn btn--secondary" href="#/tasks">返回任务</a></footer></section>`;
    }
  }

  // ---------------------------------------------------------------- 主渲染

  function currentPage() {
    const h = location.hash;
    if (h.startsWith("#/capture")) return "capture";
    if (h.startsWith("#/data")) return "data";
    if (h.startsWith("#/settings")) return "settings";
    return "tasks";
  }

  // 与采集页模态框一致: 背景不参与鼠标/键盘操作, 所有退出路径都解除限制.
  function syncDrawer(open) {
    ui.drawer = open;
    els.detail.classList.toggle("is-open", open);
    els.detail.inert = narrow() && !open;
    document.body.classList.toggle("tk-drawer-open", open);
    document.documentElement.classList.toggle("is-modal-open", open);
    for (const el of els.background) el.inert = open;
    if (open) {
      els.detail.setAttribute("role", "dialog");
      els.detail.setAttribute("aria-modal", "true");
    } else {
      els.detail.removeAttribute("role");
      els.detail.removeAttribute("aria-modal");
    }
  }

  function closeDrawer() {
    ui.drawer = false;
    render();
  }

  function trapTab(ev) {
    const items = [...els.detail.querySelectorAll('button:enabled, a[href], [tabindex="0"]')];
    const i = items.indexOf(document.activeElement);
    if (i < 0 || (ev.shiftKey ? i === 0 : i === items.length - 1)) {
      ev.preventDefault();
      (ev.shiftKey ? items[items.length - 1] : items[0])?.focus();
    }
  }

  function render() {
    const page = currentPage();
    const sum = B().summary();
    const wasOpen = els.detail.classList.contains("is-open");
    renderHeader(sum);
    const onTasks = page === "tasks";
    els.page.hidden = !onTasks;
    els.placeholder.hidden = onTasks;
    if (!onTasks) {
      // 离开任务页后, 返回同一任务链接也应按显式导航处理.
      ui.route = null;
      syncDrawer(false);
      renderPlaceholder(page, sum);
      return;
    }
    const list = B().list();
    let items = visible(list);
    resolveSelection(items, list.tabs.all);
    items = visible(list);
    syncUrl();
    syncDrawer(ui.drawer && narrow() && !!ui.selected);
    renderSummary(sum);
    renderList(list, items, sum);
    renderDetail(sum, items);
    if (ui.drawer && !els.detail.contains(document.activeElement)) {
      els.detail.querySelector("#tk-detail-title")?.focus({ preventScroll: true });
    } else if (wasOpen && !ui.drawer) {
      focusSelectedCard();
    }
  }

  // ---------------------------------------------------------------- 交互

  function pick(id, opts) {
    if (ui.selected !== id) { ui.error = null; ui.copied = false; }
    ui.selected = id;
    if (narrow() && opts?.open) {
      cancelPendingSearch();
      ui.drawer = true;
    }
    syncUrl();
    render();
    if (opts?.focusCard) focusSelectedCard();
  }

  async function primary() {
    const d = B().detail(ui.selected);
    if (!d) return;
    const pr = d.primary;
    if (pr.action === "goto_capture") { onNavigate("capture"); return; }
    if (pr.action !== "select" || !pr.enabled) return;
    ui.busy = "select";
    ui.error = null;
    render();
    const res = await B().selectTask(d.id);
    ui.busy = null;
    if (res.ok) { onNavigate("capture"); return; }
    ui.error = { taskId: d.id, text: res.error };
    render();
  }

  async function trial() {
    ui.busy = "trial";
    render();
    const res = await B().selectTrial();
    ui.busy = null;
    if (res.ok) onNavigate("capture");
    else render();
  }

  // 概览条筛选: 再点一次取消. 打开时清空搜索, 匹配的任务都在 "待采集" 时停在 "待采集", 否则切到 "全部" (含已完成, 已取消).
  function setFilter(flag) {
    ui.filter = flag && ui.filter !== flag ? flag : null;
    ui.error = null;
    if (ui.filter) {
      cancelPendingSearch("");
      const hits = B().list().tabs.all.filter((c) => hasFlag(c, ui.filter));
      ui.tab = hits.every((c) => c.tab === "todo") ? "todo" : "all";
    }
    render();
  }

  function setTab(tab) {
    ui.tab = tab;
    ui.error = null;
    ui.selected = null;
    history.replaceState(null, "", "#/tasks");
    render();
  }

  function focusSelectedCard() {
    const el = els.list.querySelector(".tk-item.is-selected") || els.list.querySelector("#tk-search");
    el?.focus();
  }

  function onClick(ev) {
    if (ev.target.closest("#demo")) return;
    const t = ev.target.closest("[data-act]");
    if (!t) return;
    // 不可用的按钮可聚焦但不执行 (原因已写在 title 与按钮上方).
    if (t.getAttribute?.("aria-disabled") === "true") { ev.preventDefault(); return; }
    switch (t.dataset.act) {
      case "pick": pick(t.dataset.id, { open: true }); break;
      case "tab": setTab(t.dataset.tab); break;
      case "filter": setFilter(t.dataset.flag); break;
      case "clear-filters": cancelPendingSearch(""); ui.filter = null; ui.selected = null; render(); break;
      case "sync": B().sync(); break;
      case "primary": primary(); break;
      case "goto_capture": onNavigate("capture"); break;
      case "trial": trial(); break;
      case "close": closeDrawer(); break;
      case "retry": {
        const id = t.dataset.id;
        ui.busy = id;
        render();
        B().retryReport(id).then(() => { ui.busy = null; render(); });
        break;
      }
      case "copy": {
        ev.preventDefault();
        if (navigator.clipboard) navigator.clipboard.writeText(t.dataset.code).catch(() => {});
        ui.copied = true;
        render();
        setTimeout(() => { ui.copied = false; render(); }, 1500);
        break;
      }
      case "ref": ev.preventDefault(); break;
      case "claim": B().setOperator(true); break;
      default: break;
    }
  }

  function onKeydown(ev) {
    if (ui.drawer) {
      if (ev.key === "Escape") { ev.preventDefault(); closeDrawer(); }
      else if (ev.key === "Tab") trapTab(ev);
      return; // 不让 / 和方向键操作遮罩后的搜索、列表.
    }
    const target = ev.target instanceof Element ? ev.target : document.body;
    if (target.closest("#demo")) return;
    const inInput = target.matches("input, textarea, select");
    if (ev.key === "/" && !inInput && currentPage() === "tasks") {
      const s = document.getElementById("tk-search");
      if (s) { ev.preventDefault(); s.focus(); }
      return;
    }
    if (ev.key === "Escape") {
      if (target.id === "tk-search" && (ui.query || searchTimer)) { ev.preventDefault(); cancelPendingSearch(""); render(); return; }
    }
    // 标签页: ← → 切换 (同数据页).
    if (target.matches(".dp-tab") && (ev.key === "ArrowRight" || ev.key === "ArrowLeft")) {
      ev.preventDefault();
      const i = TABS.findIndex((x) => x.id === ui.tab);
      setTab(TABS[(i + (ev.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length].id);
      els.list.querySelector('.dp-tab[aria-selected="true"]').focus();
      return;
    }
    // 列表: ↑ ↓ Home End 移动选中, Enter 聚焦详情标题 (不直接去采集, design.md §5.4).
    if (target.matches(".tk-item")) {
      const items = visible(B().list());
      const i = items.findIndex((c) => c.id === ui.selected);
      let next = null;
      if (ev.key === "ArrowDown") next = items[Math.min(items.length - 1, i + 1)];
      else if (ev.key === "ArrowUp") next = items[Math.max(0, i - 1)];
      else if (ev.key === "Home") next = items[0];
      else if (ev.key === "End") next = items[items.length - 1];
      else if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (narrow()) pick(ui.selected, { open: true });
        else document.getElementById("tk-detail-title").focus();
        return;
      }
      if (next) { ev.preventDefault(); pick(next.id, { focusCard: true }); }
    }
  }

  let searchTimer = null;
  // 防抖期间输入框的实际值可能与上次渲染不同, 显式跳转不能被旧搜索覆盖.
  function cancelPendingSearch(query = ui.query) {
    clearTimeout(searchTimer);
    searchTimer = null;
    ui.query = query;
    const input = els.list.querySelector("#tk-search");
    if (input && input.value !== query) input.value = query;
  }

  function onInput(ev) {
    if (ev.target.id !== "tk-search") return;
    clearTimeout(searchTimer);
    const v = ev.target.value;
    searchTimer = setTimeout(() => { searchTimer = null; ui.query = v; ui.selected = null; render(); }, 200);
  }

  function mount(opts) {
    els = {
      header: document.getElementById("app-header-status"),
      page: document.getElementById("tk"),
      summary: document.getElementById("tk-summary"),
      list: document.getElementById("tk-list"),
      detail: document.getElementById("tk-detail"),
      background: ["app-header", "side-nav", "tk-summary", "tk-list", "demo"].map((id) => document.getElementById(id)),
      placeholder: document.getElementById("placeholder"),
    };
    onNavigate = opts.onNavigate;
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKeydown);
    document.addEventListener("input", onInput);
    document.getElementById("tk-scrim").addEventListener("click", closeDrawer);
    drawerMedia.addEventListener("change", render);
    B().subscribe(render);
    render();
    return {
      render,
      selected: () => ui.selected,
      resetUi() {
        cancelPendingSearch("");
        Object.assign(ui, { route: null, tab: "todo", filter: null, selected: null, busy: null, error: null, drawer: false, copied: false });
      },
    };
  }

  window.TasksView = { mount };
})();
