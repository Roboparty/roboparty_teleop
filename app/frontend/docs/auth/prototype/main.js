// 登录原型入口: 组装各模块, 负责路由门禁与页面外壳. 单页路由用 hash 模拟; 正式实现中由前端路由接管.
(() => {
  const { config, dom, format, createAuth, createActivityLog, createLoginView, createHeader, mountDemoPanel } = window.LoginPrototype;
  const { api, demo, STORAGE_KEY } = window.MockAuthBackend;
  const { APP_NAME, LOGO_SRC, PAGES, POLL_MS } = config;
  const { $ } = dom;

  // -- 路由 --

  function parseHash() {
    const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
    return { path: path || "capture", params: new URLSearchParams(query || "") };
  }

  function go(hash) {
    if (location.hash === hash) render();
    else location.hash = hash;
  }

  function currentPageId() {
    const { path } = parseHash();
    return PAGES.some((p) => p.id === path) ? path : "capture";
  }

  // 未登录只能进登录页; 已登录访问登录页时回到原页面.
  function render() {
    const { path, params } = parseHash();
    if (path === "login") {
      if (auth.session) return go(`#/${params.get("next") || "capture"}`);
      return showLogin(params.get("reason"));
    }
    const page = PAGES.find((p) => p.id === path);
    if (!page) return go("#/capture");
    if (!auth.session) return go(`#/login?next=${page.id}`);
    showApp(page);
  }

  function showLogin(reason) {
    document.title = `登录 · ${APP_NAME}`;
    $("app-view").hidden = true;
    loginView.show(reason);
  }

  function showApp(page) {
    document.title = `${page.label} · ${APP_NAME}`;
    loginView.hide();
    $("app-view").hidden = false;
    nav.setCurrent(page.id);
    $("page-title").textContent = `${page.label} (页面内容示意)`;
    $("page-desc").textContent = page.desc;
    renderSession();
    log.syncHeight();
  }

  function renderSession() {
    const s = auth.session;
    if (!s) return;
    header.render();
    // 页面内容示意: 只读时写操作置灰并就近无框说明原因 (DESIGN.md §5 / §6.2).
    const reason = s.mode === "watch" ? `只读观看: 账号 ${s.account} 已在另一处操作.` : "";
    $("demo-action").disabled = Boolean(reason);
    $("demo-action").title = reason;
    $("demo-action-reason").textContent = reason;
  }

  // -- 组装 --

  const log = createActivityLog($("cp-log"));

  const auth = createAuth({
    api,
    // 原型里每个标签页是一处; 来源地址固定为本机, 浏览器与系统取自 UA.
    place: { ip: "127.0.0.1", agent: format.describeAgent(navigator.userAgent) },
    onChange: renderSession,
    onLog: log.add,
    // 会话失效 (已到期, 已退出, 被服务端踢出等): 统一回到登录页, 并记住原页面.
    onLeave(reason) {
      const next = currentPageId();
      for (const d of document.querySelectorAll("dialog[open]")) d.close();
      header.closeMenu();
      go(`#/login?reason=${reason}&next=${next}`);
    },
  });

  const loginView = createLoginView({
    auth,
    onLoggedIn(res, level, text) {
      log.clear();
      auth.adopt(res);
      log.add(level, text);
      go(`#/${parseHash().params.get("next") || "capture"}`);
    },
  });

  const header = createHeader({ auth });

  createBrand($("brand"), {
    logoSrc: LOGO_SRC,
    href: PAGES[0].href,
    label: PAGES[0].label,
    onNavigate: () => go(PAGES[0].href),
  });
  const nav = createSideNav($("side-nav"), {
    items: PAGES,
    current: currentPageId(),
    onNavigate: (id) => go(PAGES.find((p) => p.id === id).href),
  });

  $("demo-action").addEventListener("click", () => log.add("info", "已发送「开始任务」(示意)."));

  const demoPanel = mountDemoPanel({
    demo,
    getToken: () => auth.token,
    onChange: tick,
    onReset() {
      loginView.forget();
      log.clear();
      if (auth.token) auth.leave("invalid");
      else go("#/login");
    },
  });

  // 状态同步 (正式实现为实时状态流推送).
  function tick() {
    demoPanel.render();
    auth.sync();
  }

  async function main() {
    // 页面加载: 有令牌先确认会话是否仍有效, 再决定进入页面还是登录页.
    const reason = await auth.restore();
    if (reason) {
      const { path, params } = parseHash();
      const next = path === "login" ? params.get("next") || "capture" : currentPageId();
      history.replaceState(null, "", `#/login?reason=${reason}&next=${encodeURIComponent(next)}`);
    }
    addEventListener("hashchange", render);
    // 其他标签页改变了共享状态时立即同步.
    addEventListener("storage", (ev) => { if (ev.key === STORAGE_KEY) tick(); });
    render();
    setInterval(tick, POLL_MS);
  }

  main();
})();
