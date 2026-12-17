/* 任务页 prototype 入口: 页面外壳 (复用 side-nav 原型组件), hash 路由, 演示面板.
 * 根路由去向由后端快照的 tasks.home 决定, 品牌标识始终导航到任务页 (design.md §2.2). */
(function () {
  "use strict";

  // 导航图标. 任务: Lucide clipboard-list; 数据, 设置: Lucide database, settings (ISC 许可); 采集为自绘, 与 side-nav 原型相同.
  const ICONS = {
    tasks:
      '<rect width="8" height="4" x="8" y="2" rx="1" ry="1"/>' +
      '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>' +
      '<path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
    capture:
      '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/>' +
      '<path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>' +
      '<circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>',
    data:
      '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
    settings:
      '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>' +
      '<circle cx="12" cy="12" r="3"/>',
  };

  // 侧栏顺序: 任务 → 采集 → 数据 → 设置 (design.md §2.2).
  const PAGES = [
    { id: "tasks", label: "任务", href: "#/tasks", icon: ICONS.tasks },
    { id: "capture", label: "采集", href: "#/capture", icon: ICONS.capture },
    { id: "data", label: "数据", href: "#/data", icon: ICONS.data },
    { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings },
  ];

  const pageOf = () => (PAGES.find((p) => location.hash.startsWith(p.href)) || PAGES[0]).id;
  // 根路由: 当前批次已开始时进入采集, 否则进入任务 (后端下发 home).
  const homeHref = () => (TasksMock.summary().home === "capture" ? "#/capture" : "#/tasks");
  const tasksHref = PAGES.find((page) => page.id === "tasks").href;

  createBrand(document.getElementById("brand"), {
    logoSrc: "../../../assets/logo/logo矢量_蓝色.svg",
    href: tasksHref,
    label: "任务",
    onNavigate: () => { location.hash = tasksHref; },
  });

  // 先载入场景并解析首页, 避免 mount 首次渲染提前把空 hash 写成任务详情.
  const params = new URLSearchParams(location.search);
  const scene = params.get("scene");
  if (scene) TasksMock.reset(scene);
  if (!location.hash || location.hash === "#/" || location.hash === "#") {
    history.replaceState(null, "", homeHref());
  }

  const nav = createSideNav(document.getElementById("side-nav"), {
    items: PAGES,
    current: pageOf(),
    onNavigate: (id) => { location.hash = PAGES.find((p) => p.id === id).href; },
  });

  const view = TasksView.mount({
    onNavigate: (id) => { location.hash = PAGES.find((p) => p.id === id).href; },
  });

  function onRoute() {
    if (!location.hash || location.hash === "#/" || location.hash === "#") {
      history.replaceState(null, "", homeHref());
    }
    const page = pageOf();
    nav.setCurrent(page);
    document.title = `${PAGES.find((p) => p.id === page).label} · RoboParty 遥操作`;
    view.render();
  }
  addEventListener("hashchange", onRoute);

  // ---------------------------------------------------------------- 原型演示面板 (不属于任务页设计)
  // 结构与样式与采集页原型的演示面板 (capture/prototype/demo/panel.js) 相同: 折叠按钮, 场景下拉, 分组小标题, 按钮与勾选项.

  onRoute();

  const demo = document.getElementById("demo");
  let collapsed = params.get("demo") === "0" || (params.get("demo") !== "1" && innerWidth < 1200);

  const esc = (v) => String(v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const chk = (key, label, checked) => `<label><input type="checkbox" data-demo="${key}"${checked ? " checked" : ""}>${label}</label>`;

  function renderDemo() {
    demo.dataset.collapsed = String(collapsed);
    if (collapsed) {
      demo.innerHTML = '<button type="button" class="demo__toggle" data-demo-toggle aria-expanded="false">▸ 原型演示</button>';
      return;
    }
    const d = TasksMock.demoState();
    demo.innerHTML = `
      <button type="button" class="demo__toggle" data-demo-toggle aria-expanded="true">▾ 原型演示 <span class="muted" style="font-weight:400">(不属于设计)</span></button>
      <h5>场景</h5>
      <select class="input" style="height:30px" data-demo="scene" aria-label="载入场景">
        <option value="">载入场景…</option>${TasksMock.SCENES.map((s) => `<option value="${s.id}">${esc(s.label)}</option>`).join("")}</select>
      <h5>任务平台</h5>
      ${TasksMock.DEMO_EVENTS.map((e) => `<button type="button" class="btn btn--secondary" data-demo="event" data-id="${e.id}">${esc(e.label)}</button>`).join("")}
      ${chk("offline", "任务平台离线", d.offline)}
      <h5>外壳状态</h5>
      ${chk("readOnly", "只读观看 (另一窗口持有)", d.readOnly)}
      ${chk("disconnected", "后端连接中断", d.disconnected)}
      <p class="demo__note">当前场景: ${esc((TasksMock.SCENES.find((s) => s.id === TasksMock.scene) || {}).label || "")}. "平台…" 事件作用于当前选中的任务; 原型时钟从 2026-12-14 15:30 开始.</p>`;
  }

  function onDemo(ev) {
    ev.stopPropagation(); // 演示面板的操作由面板自己处理.
    const t = ev.target.closest("[data-demo], [data-demo-toggle]");
    if (!t) return;
    if (t.hasAttribute("data-demo-toggle")) { collapsed = !collapsed; renderDemo(); return; }
    const k = t.dataset.demo;
    if (ev.type === "click" && t.tagName === "BUTTON") {
      if (k === "event") TasksMock.demoEvent(t.dataset.id, view.selected());
      return;
    }
    if (ev.type !== "change") return;
    if (k === "scene") {
      if (!t.value) return;
      view.resetUi();
      history.replaceState(null, "", `?scene=${t.value}${params.get("demo") ? `&demo=${params.get("demo")}` : ""}#/tasks`);
      TasksMock.reset(t.value);
      location.hash = homeHref();
      onRoute();
      return;
    }
    if (k === "offline") TasksMock.setPlatformReachable(!t.checked);
    if (k === "readOnly") TasksMock.setOperator(!t.checked);
    if (k === "disconnected") TasksMock.setConnected(!t.checked);
  }

  demo.addEventListener("click", onDemo);
  demo.addEventListener("change", onDemo);
  TasksMock.subscribe(renderDemo);
  renderDemo();
})();
