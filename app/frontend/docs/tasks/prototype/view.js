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
  };
  const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICON[name]}</svg>`;
  const spin = '<span class="spin" aria-hidden="true"></span>';
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const radioAttrs = (checked) => ` role="radio" aria-checked="${checked}" tabindex="${checked ? 0 : -1}"`;

  // ---- 与采集页 task-card.js 相同的布局部件 ----
  const panelHero = ({ id, title, tags = "", aside = "", sub = "", titleAttrs = "" }) => `<header class="panel-hero">
    <div class="panel-hero__row"><h2 class="card__title" id="${id}"${titleAttrs}>${title}</h2>${tags}${aside ? `<span class="spacer"></span>${aside}` : ""}</div>
    ${sub ? `<p class="panel-hero__sub">${sub}</p>` : ""}</header>`;
  const section = ({ ico, title, aside = "", body }) => `<section class="sec">
    <header class="sec__head sec__head--solo"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span>
      <div class="sec__hd"><h3 class="sec__title">${title}</h3></div>${aside}</header>
    <div class="sec__body">${body}</div></section>`;
  const resItem = (ico, k, v, { tone = "", sub = "", title = "" } = {}) => `<div class="res${tone ? ` is-${tone}` : ""}"><span class="res__ico" aria-hidden="true">${icon(ico)}</span>
    <span class="res__txt"><span class="res__k">${k}</span><span class="res__v tnum"${title ? ` title="${esc(title)}"` : ""}>${v}${sub ? ` <span class="res__k">${esc(sub)}</span>` : ""}</span></span></div>`;
  const xlButton = ({ label, lead = "", busy = false, disabled = false, attrs = "" }) =>
    `<button type="button" class="btn btn--primary btn--xl btn--center${busy ? " is-busy" : ""}"${attrs}${disabled ? " disabled" : ""}><span class="btn__label">${busy ? spin : lead}${label}</span></button>`;

  const TAG_TONE = { brand: "tag--primary", warn: "tag--warn", ok: "tag--ok", err: "tag--err", neutral: "" };
  const tagHtml = (f) => `<span class="tag ${TAG_TONE[f.tone] || ""}">${esc(f.label)}</span>`;

  const TABS = [
    { id: "todo", label: "待采集" },
    { id: "done", label: "已完成" },
    { id: "all", label: "全部" },
  ];

  const ui = { tab: "todo", query: "", selected: null, busy: null, error: null, drawer: false, menu: false, copied: false, route: null };

  let els;
  let onNavigate;
  const narrow = () => matchMedia("(max-width: 1100px)").matches;

  // ---------------------------------------------------------------- 路由辅助

  function routeTaskId() {
    const m = location.hash.match(/^#\/tasks\/([^/?#]+)/);
    return m ? decodeURIComponent(m[1]) : null;
  }

  function visible(list) {
    const q = ui.query.trim().toLowerCase();
    const items = list.tabs[ui.tab];
    return q ? items.filter((c) => c.searchText.includes(q)) : items;
  }

  // 只有外部导航才优先采用 URL. 搜索、筛选与推送刷新按当前结果维护选中项.
  function resolveSelection(items, all) {
    const fromRoute = routeTaskId();
    if (location.hash !== ui.route && fromRoute && all.some((c) => c.id === fromRoute)) {
      ui.query = "";
      if (!all.find((c) => c.id === fromRoute && c.tab === ui.tab) && ui.tab !== "all") ui.tab = "all";
      ui.selected = fromRoute;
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

  // ---------------------------------------------------------------- 顶部栏: 连接, 只读, 模拟账号, 账号胶囊

  function renderAccount(sum) {
    const parts = [];
    if (!sum.connected) parts.push('<span class="operator-pill" role="status">后端连接中断, 正在重连…</span>');
    if (!sum.operator) parts.push('<span class="operator-pill">只读观看<button class="operator-btn" type="button" data-act="claim">接管操作</button></span>');
    const a = sum.account;
    if (!a) {
      parts.push(`<span class="tk-acct tk-acct--out">${icon("user", "ico--sm")}未登录</span>`);
      els.account.innerHTML = parts.join("");
      return;
    }
    if (a.mock) parts.push('<span class="mock-badge" title="账号平台尚未接入, 使用模拟账号">模拟账号</span>');
    const s = sum.sync;
    parts.push(`<div class="menu menu--down tk-acct-menu">
      <button class="tk-acct" type="button" data-act="menu" aria-haspopup="menu" aria-expanded="${ui.menu}" title="${esc(a.name)}">
        <span class="tk-acct__avatar" aria-hidden="true">${esc(a.name.slice(0, 1))}</span><span class="tk-acct__name">${esc(a.name)}</span>
      </button>
      ${ui.menu ? `<div class="menu__pop" role="menu" aria-label="账号">
        <div class="menu__info" role="none"><b>${esc(a.name)}</b><span>账号 ID <span class="tnum">${esc(a.id)}</span></span><span>采集电脑 <span class="tnum">${esc(a.station)}</span></span></div>
        <div class="menu__item" role="none" aria-disabled="true"><b>任务同步</b><span>${esc(s.text)}</span></div>
        <button class="menu__item" type="button" role="menuitem" aria-disabled="true" data-act="noop"><b>退出登录</b><span>账号平台尚未接入</span></button>
      </div>` : ""}
    </div>`);
    els.account.innerHTML = parts.join("");
  }

  // ---------------------------------------------------------------- 概览条 (与采集页批次条同一布局栏)

  const SYNC_TONE = { ok: "is-ok", warn: "is-warn", err: "is-err", muted: "" };

  function renderSummary(sum) {
    const c = sum.counts;
    const s = sum.sync;
    if (!sum.account) {
      els.summary.innerHTML = `<h1 class="bb-title">我的任务</h1><span class="bb-spacer"></span>
        <span class="sb-pill"><span class="sb-dot" aria-hidden="true"></span><span class="v">未登录</span></span>`;
      return;
    }
    const item = (k, n, { flag = "", tab = "", warn = false, unit = "", title = "" } = {}) =>
      `<button class="bb-item tk-count${warn ? " is-warn" : ""}" type="button" data-act="${tab ? "tab" : "jump"}" ${tab ? `data-tab="${tab}"` : `data-flag="${flag}"`}${title ? ` title="${esc(title)}"` : ""}>
        <span class="bb-k">${k}</span><span class="bb-v tnum">${n}</span>${unit ? `<span class="bb-k">${unit}</span>` : ""}</button>`;
    const items = [item("待采集", c.todo, { tab: "todo" })];
    if (c.dueSoon) items.push(item("今明截止", c.dueSoon, { flag: "due_soon", warn: true }));
    if (c.overdue) items.push(item("已逾期", c.overdue, { flag: "overdue", warn: true }));
    if (c.pendingBatches) items.push(item("待上报", c.pendingBatches, { flag: "report", unit: "批", warn: c.reportIssue,
      title: c.reportIssue ? "有批次上报失败或被平台拒收" : "批次结束后排队上报任务平台" }));
    const syncing = s.state === "syncing";
    els.summary.innerHTML = `
      <h1 class="bb-title">我的任务</h1>
      ${items.join("")}
      <span class="bb-spacer"></span>
      <span class="tk-sync">
        <span class="sb-pill ${syncing ? "is-busy" : SYNC_TONE[s.tone] || ""}" title="${esc(s.title)}"><span class="sb-dot" aria-hidden="true"></span><span class="v">${esc(s.text)}</span></span>
        <button class="btn btn--secondary btn--sm${syncing ? " is-busy" : ""}" type="button" data-act="sync" ${syncing ? "disabled" : ""} title="立即从任务平台同步">${syncing ? spin : icon("refresh", "ico--sm")}同步</button>
      </span>`;
  }

  // ---------------------------------------------------------------- 左栏: 任务列表

  function progressBar(c, big) {
    const p = c.progress;
    const pct = (n) => `${Math.min(100, (n / c.target) * 100)}%`;
    const tone = c.status.id === "completed" ? "ok" : c.status.id === "paused" || c.status.id === "cancelled" ? "idle" : "";
    const settled = Math.min(p.settled, c.target);
    return `<span class="tk-pbar${big ? " tk-pbar--lg" : ""}${tone ? ` tk-pbar--${tone}` : ""}" aria-hidden="true">
      <span class="tk-pbar__fill" style="width:${pct(settled)}"></span>
      ${p.current ? `<span class="tk-pbar__cur" style="left:${pct(settled)};width:${pct(Math.min(p.current, c.target - settled))}"></span>` : ""}
    </span>`;
  }

  function itemHtml(c) {
    const sel = c.id === ui.selected;
    const meta = [`<span class="tk-code">${esc(c.code)}</span>`];
    if (c.due) meta.push(`<span class="${c.due.overdue ? "tk-warn-text" : ""}">截止 ${esc(c.due.short)}</span>`);
    meta.push(`<span>${esc(c.assignedBy)}分配</span>`);
    const p = c.progress;
    const nums = c.status.id === "completed"
      ? `<span class="tk-ok-text">已采完</span> · <span class="tnum">${p.done} / ${c.target} 段</span>`
      : `<span class="tnum">${p.done} / ${c.target} 段</span> · 剩余 <span class="tnum">${p.remaining}</span>`;
    const muted = ["paused", "cancelled", "completed"].includes(c.status.id);
    return `<li class="tk-item${sel ? " is-selected" : ""}${c.current ? " is-current" : ""}${muted ? " is-muted" : ""}" role="option" id="opt-${esc(c.id)}"
          aria-selected="${sel}" tabindex="${sel ? 0 : -1}" data-act="pick" data-id="${esc(c.id)}">
        <div class="tk-item__row"><span class="tk-item__title" title="${esc(c.title)}">${esc(c.title)}</span><span class="tk-item__tags">${c.flags.slice(0, 2).map(tagHtml).join("")}</span></div>
        <div class="tk-item__meta">${meta.join('<span aria-hidden="true">·</span>')}</div>
        <div class="tk-item__progress">${progressBar(c)}<span class="tk-item__nums">${nums}</span></div>
        <span class="sr-only">${esc(c.status.label)}</span>
      </li>`;
  }

  function emptyHtml({ ico, title, help, actions = "" }) {
    return `<div class="tk-empty"><span class="sec__ico" aria-hidden="true">${icon(ico)}</span><p class="tk-empty__title">${title}</p>${help ? `<p class="help">${help}</p>` : ""}${actions}</div>`;
  }

  function renderList(list, items, sum) {
    if (!sum.account) {
      els.list.innerHTML = `${panelHero({ id: "tk-list-title", title: "任务列表" })}<div class="panel__body">${emptyHtml({
        ico: "user", title: "未登录, 无法获取分配给你的任务",
        help: "登录由账号平台提供, 平台接入后在这里登录. 现场采集不依赖登录, 可以先体验一段.",
        actions: `<button class="btn btn--primary" type="button" disabled title="账号平台尚未接入">登录</button>
          <button class="btn btn--secondary${ui.busy === "trial" ? " is-busy" : ""}" type="button" data-act="trial" ${sum.operator && !ui.busy ? "" : "disabled"}>${ui.busy === "trial" ? spin : ""}体验一段</button>`,
      })}</div>`;
      return;
    }
    const focusSearch = document.activeElement && document.activeElement.id === "tk-search";
    const pos = focusSearch ? document.activeElement.selectionStart : null;
    const chips = TABS.map((t) => `<button type="button" class="chip"${radioAttrs(ui.tab === t.id)} data-act="tab" data-tab="${t.id}">${t.label} <span class="tnum">${list.counts[t.id]}</span></button>`).join("");
    const q = ui.query.trim();
    let body;
    if (!items.length) {
      body = q
        ? emptyHtml({ ico: "search", title: `没有匹配 "${esc(q)}" 的任务`, actions: '<button class="btn btn--link" type="button" data-act="clear">清除搜索</button>' })
        : emptyHtml({ ico: "inbox", title: ui.tab === "done" ? "还没有已完成的任务" : "暂无待采集任务", help: "新任务由采集负责人在任务平台分配, 同步后显示在这里." });
    } else {
      body = `<ul class="tk-list" role="listbox" aria-label="任务" aria-activedescendant="opt-${esc(ui.selected || "")}">${items.map(itemHtml).join("")}</ul>`;
    }
    els.list.innerHTML = `
      <header class="panel-hero">
        <div class="panel-hero__row"><h2 class="card__title" id="tk-list-title">任务列表</h2><span class="spacer"></span>
          <div class="lg-filter" role="radiogroup" aria-label="筛选">${chips}</div></div>
        <label class="tk-search">${icon("search", "ico--sm")}<span class="sr-only">搜索任务</span>
          <input class="input" id="tk-search" type="search" placeholder="搜索任务名, 代号, 分配人" value="${esc(ui.query)}" autocomplete="off"></label>
      </header>
      <div class="panel__body">${body}</div>`;
    if (focusSearch) {
      const inp = els.list.querySelector("#tk-search");
      inp.focus();
      if (pos != null) inp.setSelectionRange(pos, pos);
    }
    const selEl = els.list.querySelector(".tk-item.is-selected");
    if (selEl) selEl.scrollIntoView({ block: "nearest" });
  }

  // ---------------------------------------------------------------- 右栏: 任务详情

  const REPORT_ICON = { ok: "check", warn: "alert", err: "alert" };

  function renderDetail(sum, items) {
    const d = ui.selected ? B().detail(ui.selected) : null;
    els.detail.classList.toggle("is-open", ui.drawer);
    document.body.classList.toggle("tk-drawer-open", ui.drawer && narrow());
    if (!sum.account || !d) {
      const trial = sum.account && !items.length && !ui.query.trim() && ui.tab === "todo";
      els.detail.innerHTML = `${panelHero({ id: "tk-detail-title", title: "任务详情" })}<div class="panel__body">${trial ? emptyHtml({
        ico: "clipboard", title: "暂无可采集的任务", help: "想熟悉流程, 可以先体验一段 (不绑定任务, 只录一段).",
        actions: `<button class="btn btn--secondary${ui.busy === "trial" ? " is-busy" : ""}" type="button" data-act="trial" ${sum.operator && sum.batch.state === "draft" && !ui.busy ? "" : "disabled"}>${ui.busy === "trial" ? spin : ""}体验一段</button>`,
      }) : emptyHtml({ ico: "clipboard", title: sum.account ? "选择左侧的任务查看详情" : "登录后显示任务详情" })}</div>`;
      return;
    }
    const p = d.progress;
    const pr = d.primary;
    const err = ui.error && ui.error.taskId === d.id ? ui.error.text : null;
    const busy = ui.busy === "select";
    const reason = !pr.enabled && pr.reason ? pr.reason : err;

    // 标题区: 标题 + 状态标签; 次要入口 (回到采集) 与关闭放在右上角, 底部只有一个主按钮.
    const statusTag = { label: d.status.label, tone: d.status.id === "completed" ? "ok" : "neutral" };
    const tags = [statusTag, ...d.flags.filter((f) => f.label !== d.status.label)].map(tagHtml).join("");
    const aside = [
      pr.secondary ? `<button class="btn btn--secondary btn--sm" type="button" data-act="goto_capture">${esc(pr.secondary.label)}</button>` : "",
      ui.drawer ? `<button class="btn btn--secondary btn--sm btn--icon" type="button" data-act="close" title="关闭 (Esc)" aria-label="关闭详情">${icon("close")}</button>` : "",
    ].join("");
    const sub = `<span class="tk-code">${esc(d.code)}</span>
      <button class="tk-copy" type="button" data-act="copy" data-code="${esc(d.code)}" title="${ui.copied ? "已复制" : "复制录制代号"}" aria-label="复制录制代号">${icon(ui.copied ? "check" : "copy", "ico--sm")}</button>
      <span aria-hidden="true">·</span><span>${esc(d.assignedBy)}分配</span><span aria-hidden="true">·</span><span class="tnum">${esc(d.assignedAt)}</span>
      ${d.stale ? '<span aria-hidden="true">·</span><span class="tk-warn-text">任务要求可能已在平台更新</span>' : ""}`;

    const progress = section({
      ico: "chart", title: "进度",
      aside: d.status.id === "completed" ? '<span class="tag tag--ok">已采完</span>' : `<span class="tag">剩余 ${p.remaining} 段</span>`,
      body: `<div class="tk-prog"><span class="tk-prog__n tnum">${p.done} / ${d.target}<small>段</small></span>${progressBar(d, true)}</div>
        <div class="res-group">
          ${resItem("database", d.progressLabels.platform, `<b>${p.platform}</b> 段`)}
          ${resItem("cloudUpload", d.progressLabels.pending, `<b>${p.pending}</b> 段`, { tone: p.pending ? "warn" : "" })}
          ${resItem("film", "当前批次", `<b>${p.current}</b> 段`)}
          ${p.rejected ? resItem("alert", "上报未成功", `<b>${p.rejected}</b> 段`, { tone: "err" }) : ""}
        </div>
        <p class="help">${esc(d.progressHelp)}</p>`,
    });

    const req = section({
      ico: "clipboard", title: "任务要求",
      body: `<div class="res-group tk-res-3">${d.req.map((r) => resItem(r.ico, r.k, esc(r.v), { tone: r.tone, sub: r.sub, title: r.v })).join("")}</div>`,
    });

    const instr = section({ ico: "fileText", title: "任务指令", body: `<div class="ios-group tk-text">${esc(d.instruction)}</div>` });

    const refs = d.refs.length ? section({
      ico: "paperclip", title: "参考资料",
      body: `<div class="ios-group">${d.refs.map((r) => `<a class="ios-row tk-ref${d.refsOffline ? " is-disabled" : ""}" href="#" data-act="ref" ${d.refsOffline ? 'aria-disabled="true" title="离线, 恢复网络后可打开"' : 'title="在新标签页打开 (原型无真实链接)"'}>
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
            <td><span class="tk-report tk-report--${rp.tone}"${rp.title ? ` title="${esc(rp.title)}"` : ""}>${rb || rp.busy ? spin : REPORT_ICON[rp.tone] ? icon(REPORT_ICON[rp.tone], "ico--sm") : ""}${esc(rb ? "上报中…" : rp.label)}</span></td>
            <td class="tk-table__act">
              ${r.retry ? `<button class="btn btn--link" type="button" data-act="retry" data-id="${esc(r.id)}" ${sum.operator && !ui.busy ? "" : "disabled"}${sum.operator ? "" : ' title="只读观看: 接管操作后可重新上报"'}>重新上报</button>` : ""}
              ${r.current ? "" : `<a class="btn btn--link" href="#/data?batch=${encodeURIComponent(r.name)}">在数据页查看</a>`}
            </td></tr>`;
        }).join("")}</tbody></table></div>` : '<p class="help">本机还没有采集过这个任务.</p>';
    const records = section({ ico: "history", title: "本机采集记录", body: rows });

    const LEAD = { "去采集": "next", "回到采集": "next", "已采完": "check" };
    const lead = icon(LEAD[pr.label] || "lock", "ico--lead");
    els.detail.innerHTML = `
      ${panelHero({ id: "tk-detail-title", title: esc(d.title), titleAttrs: ' tabindex="-1"', tags, aside, sub })}
      <div class="panel__body">${progress}${req}${instr}${refs}${note}${records}</div>
      <footer class="panel__foot">
        ${reason ? `<p class="reason${err && pr.enabled ? " is-err" : ""}" id="tk-primary-reason">${icon(err && pr.enabled ? "alert" : "info", "ico--sm")}<span>${esc(reason)}</span></p>` : ""}
        ${xlButton({ label: esc(pr.label), lead, busy, disabled: !pr.enabled || busy,
          attrs: ` data-act="primary"${reason ? ` title="${esc(reason)}" aria-describedby="tk-primary-reason"` : ""}` })}
      </footer>`;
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
          ${row("任务", b.trial ? '体验一段 <span class="tag">体验</span>' : t ? `<a href="#/tasks/${encodeURIComponent(t.id)}">${esc(t.title)}</a> <span class="tk-code muted">${esc(t.code)}</span>` : '<span class="muted">选择任务</span>')}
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

  function render() {
    const page = currentPage();
    const sum = B().summary();
    renderAccount(sum);
    const onTasks = page === "tasks";
    els.page.hidden = !onTasks;
    els.placeholder.hidden = onTasks;
    if (!onTasks) {
      ui.drawer = false;
      document.body.classList.remove("tk-drawer-open");
      renderPlaceholder(page, sum);
      return;
    }
    const list = B().list();
    let items = visible(list);
    resolveSelection(items, list.tabs.all);
    items = visible(list);
    syncUrl();
    renderSummary(sum);
    renderList(list, items, sum);
    renderDetail(sum, items);
  }

  // ---------------------------------------------------------------- 交互

  function pick(id, opts) {
    if (ui.selected !== id) { ui.error = null; ui.copied = false; }
    ui.selected = id;
    if (narrow() && opts && opts.open) ui.drawer = true;
    syncUrl();
    render();
    if (opts && opts.focusCard) {
      const el = els.list.querySelector(`[data-id="${CSS.escape(id)}"]`);
      if (el) el.focus();
    }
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

  function jumpTo(flag) {
    ui.tab = "todo";
    ui.query = "";
    const hit = B().list().tabs.todo.find((c) => c.flags.some((f) => f.id === flag));
    if (hit) pick(hit.id, { open: true });
    else render();
  }

  function setTab(tab) {
    ui.tab = tab;
    ui.error = null;
    ui.selected = null;
    history.replaceState(null, "", "#/tasks");
    render();
  }

  function focusSelectedCard() {
    const el = els.list.querySelector(".tk-item.is-selected");
    if (el) el.focus();
  }

  function onClick(ev) {
    if (ev.target.closest("#demo")) return;
    const t = ev.target.closest("[data-act]");
    if (!t) {
      if (ui.menu && !ev.target.closest(".menu__pop")) { ui.menu = false; render(); }
      return;
    }
    switch (t.dataset.act) {
      case "pick": pick(t.dataset.id, { open: true }); break;
      case "tab": setTab(t.dataset.tab); break;
      case "jump": jumpTo(t.dataset.flag); break;
      case "sync": B().sync(); break;
      case "clear": ui.query = ""; render(); break;
      case "primary": primary(); break;
      case "goto_capture": onNavigate("capture"); break;
      case "trial": trial(); break;
      case "close": ui.drawer = false; render(); focusSelectedCard(); break;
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
      case "ref": case "noop": ev.preventDefault(); break;
      case "menu":
        ui.menu = !ui.menu;
        render();
        if (ui.menu) { const f = els.account.querySelector('.menu__item[role="menuitem"]'); if (f) f.focus(); }
        break;
      case "claim": B().setOperator(true); break;
      default: break;
    }
  }

  function onKeydown(ev) {
    const target = ev.target instanceof Element ? ev.target : document.body;
    if (target.closest("#demo")) return;
    const inInput = target.matches("input, textarea, select");
    if (ev.key === "/" && !inInput && currentPage() === "tasks") {
      const s = document.getElementById("tk-search");
      if (s) { ev.preventDefault(); s.focus(); }
      return;
    }
    if (ev.key === "Escape") {
      if (ui.menu) { ui.menu = false; render(); const a = els.account.querySelector(".tk-acct"); if (a) a.focus(); return; }
      if (ui.drawer) { ui.drawer = false; render(); focusSelectedCard(); return; }
      if (target.id === "tk-search" && ui.query) { ui.query = ""; render(); return; }
    }
    // 筛选片单选组: 方向键切换.
    if (target.matches('.lg-filter .chip') && (ev.key === "ArrowRight" || ev.key === "ArrowLeft")) {
      ev.preventDefault();
      const i = TABS.findIndex((x) => x.id === ui.tab);
      setTab(TABS[(i + (ev.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length].id);
      els.list.querySelector('.lg-filter .chip[aria-checked="true"]').focus();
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
        if (narrow()) { ui.drawer = true; render(); }
        const h = document.getElementById("tk-detail-title");
        if (h) h.focus();
        return;
      }
      if (next) { ev.preventDefault(); pick(next.id, { focusCard: true }); }
    }
  }

  let searchTimer = null;
  function onInput(ev) {
    if (ev.target.id !== "tk-search") return;
    clearTimeout(searchTimer);
    const v = ev.target.value;
    searchTimer = setTimeout(() => { ui.query = v; ui.selected = null; render(); }, 200);
  }

  function mount(opts) {
    els = {
      account: document.getElementById("account"),
      page: document.getElementById("tk"),
      summary: document.getElementById("tk-summary"),
      list: document.getElementById("tk-list"),
      detail: document.getElementById("tk-detail"),
      placeholder: document.getElementById("placeholder"),
    };
    onNavigate = opts.onNavigate;
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKeydown);
    document.addEventListener("input", onInput);
    document.getElementById("tk-scrim").addEventListener("click", () => { ui.drawer = false; render(); });
    addEventListener("resize", () => { if (!narrow() && ui.drawer) { ui.drawer = false; render(); } });
    B().subscribe(render);
    render();
    return {
      render,
      selected: () => ui.selected,
      resetUi() { Object.assign(ui, { route: null, tab: "todo", query: "", selected: null, busy: null, error: null, drawer: false, menu: false }); },
    };
  }

  window.TasksView = { mount };
})();
