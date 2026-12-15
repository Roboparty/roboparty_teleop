// 登录原型的页面逻辑: 路由门禁, 登录表单, 账号占用提示, 顶部栏账号菜单, 最近操作与演示面板.
// 单页路由用 hash 模拟; 正式实现中由前端路由接管, 状态变化由实时状态流推送 (原型用 1 秒轮询代替).
const { api, demo, STORAGE_KEY } = window.MockAuthBackend;

const TOKEN_KEY = "rp-login-prototype-token";
const LAST_USER_KEY = "rp-login-prototype-last-user";
const APP_NAME = "RoboParty 数采平台";
const EXPIRY_WARN_MS = 10 * 60 * 1000;
const POLL_MS = 1000;
const LOG_VISIBLE = 3;

// 导航图标与 side-nav 原型一致. 数据, 设置, 眼睛图标取自 Lucide (ISC 许可).
const ICONS = {
  capture:
    '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/>' +
    '<path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>' +
    '<circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>',
  data: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
  settings:
    '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>' +
    '<circle cx="12" cy="12" r="3"/>',
  eye: '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>',
  eyeOff:
    '<path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/>' +
    '<path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/>' +
    '<path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/>',
};

const PAGES = [
  { id: "capture", label: "采集", href: "#/capture", icon: ICONS.capture, desc: "准备 → 批次 → 单段采集流程 → 段验收" },
  { id: "data", label: "数据", href: "#/data", icon: ICONS.data, desc: "回传 → 质检 → 归档 → 清理" },
  { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings, desc: "默认值 / 连接 / 一键诊断" },
];

const LOGIN_NOTICES = {
  expired: { text: "登录已过期, 请重新登录.", warn: false },
  logout: { text: "已退出登录.", warn: false },
  kicked: { text: "当前登录已被服务端下线, 请重新登录.", warn: true },
  invalid: { text: "登录状态已失效, 请重新登录.", warn: false },
};

const LEVELS = { info: "信息", ok: "成功", warn: "警告", error: "错误" };

const $ = (id) => document.getElementById(id);

// 原型里每个标签页是一处; 来源地址固定为本机, 浏览器与系统取自 UA.
const PLACE = { ip: "127.0.0.1", agent: describeAgent(navigator.userAgent) };

const state = {
  token: sessionStorage.getItem(TOKEN_KEY),
  session: null,
  connected: true,
  occupying: false,
  warnedExpiry: false,
  pendingLogin: null,
  view: null,
  log: [],
  logFilter: "all",
};

// -- 工具 -----------------------------------------------------------------------

function describeAgent(ua) {
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "浏览器";
  const os = /Windows/.test(ua) ? "Windows" : /Mac OS/.test(ua) ? "macOS" : /Android/.test(ua) ? "Android" : /Linux/.test(ua) ? "Linux" : "未知系统";
  return `${browser} · ${os}`;
}

const pad = (n) => String(n).padStart(2, "0");
const hm = (t) => `${pad(new Date(t).getHours())}:${pad(new Date(t).getMinutes())}`;
function dayTime(t) {
  const d = new Date(t);
  const today = new Date();
  const diff = Math.round((new Date(d).setHours(0, 0, 0, 0) - today.setHours(0, 0, 0, 0)) / 86400000);
  const day = diff === 0 ? "今天" : diff === 1 ? "明天" : diff === -1 ? "昨天" : `${d.getMonth() + 1}月${d.getDate()}日`;
  return `${day} ${hm(t)}`;
}
function formatDuration(sec) {
  const s = Math.max(0, Math.round(sec));
  if (s >= 60 && s % 60 === 0) return `${s / 60} 分钟`;
  if (s > 60) return `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
  return `${s} 秒`;
}
function placeLine(p) {
  return `${p.ip} · ${p.agent}`;
}
function presenceNode(p) {
  const span = document.createElement("span");
  const dot = document.createElement("span");
  dot.className = `sb-dot ${p.online ? "sb-dot--ok" : "sb-dot--warn"}`;
  dot.setAttribute("aria-hidden", "true");
  span.className = `kv__status ${p.online ? "kv__status--ok" : "kv__status--warn"}`;
  const text = p.online ? "在线" : `离线 ${formatDuration(Math.max(1, (Date.now() - p.last_seen_at) / 1000))}`;
  span.append(dot, document.createTextNode(text));
  return span;
}
function modeTagNode(watch) {
  const tag = document.createElement("span");
  tag.className = `tag ${watch ? "tag--warn" : "tag--ok"}`;
  const dot = document.createElement("span");
  dot.className = `sb-dot ${watch ? "sb-dot--warn" : "sb-dot--ok"}`;
  dot.setAttribute("aria-hidden", "true");
  tag.append(dot, document.createTextNode(watch ? "只读观看" : "操作中"));
  return tag;
}

function fillFacts(dl, rows) {
  dl.replaceChildren(
    ...rows.flatMap(([k, v]) => {
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      if (v instanceof Node) dd.append(v);
      else dd.textContent = v;
      return [dt, dd];
    }),
  );
}

function errorReason(code) {
  if (code === "AUTH_SESSION_EXPIRED") return "expired";
  if (code === "AUTH_SESSION_KICKED") return "kicked";
  return "invalid";
}

function addLog(level, text) {
  state.log.unshift({ at: Date.now(), level, text });
  state.log.length = Math.min(state.log.length, 30);
  renderLog();
}

// -- 路由与门禁 -------------------------------------------------------------------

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

function render() {
  const { path, params } = parseHash();
  if (path === "login") {
    if (state.session) return go(`#/${params.get("next") || "capture"}`);
    return showLogin(params);
  }
  const page = PAGES.find((p) => p.id === path);
  if (!page) return go("#/capture");
  if (!state.session) return go(`#/login?next=${page.id}`);
  showApp(page);
}

// 会话失效 (未登录, 已到期, 已退出, 被服务端踢出): 统一回到登录页, 并记住原页面.
function leaveToLogin(reason) {
  const next = currentPageId();
  state.token = null;
  state.session = null;
  sessionStorage.removeItem(TOKEN_KEY);
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  closeAccountMenu();
  go(`#/login?reason=${reason}&next=${next}`);
}

// -- 登录页 -----------------------------------------------------------------------

function showLogin(params) {
  document.title = `登录 · ${APP_NAME}`;
  const notice = LOGIN_NOTICES[params.get("reason")];
  const el = $("login-notice");
  el.hidden = !notice;
  el.textContent = notice ? notice.text : "";
  el.classList.toggle("login__notice--warn", Boolean(notice?.warn));
  if (state.view === "login") return;
  state.view = "login";
  $("app-view").hidden = true;
  $("login-view").hidden = false;
  resetLoginForm();
}

function resetLoginForm() {
  clearErrors();
  setBusy(false);
  const user = $("login-username");
  user.value = localStorage.getItem(LAST_USER_KEY) || "";
  $("login-password").value = "";
  setPasswordVisible(false);
  (user.value ? $("login-password") : user).focus();
}

function setFieldError(name, text) {
  const input = $(`login-${name}`);
  $(`login-${name}-error`).textContent = text;
  input.setAttribute("aria-invalid", text ? "true" : "false");
}

function clearErrors() {
  setFieldError("username", "");
  setFieldError("password", "");
  $("login-error").textContent = "";
}

function setBusy(busy) {
  const btn = $("login-submit");
  btn.disabled = busy;
  btn.classList.toggle("is-busy", busy);
  btn.innerHTML = busy ? '<span class="spin" aria-hidden="true"></span>登录中…' : "登录";
  $("login-username").readOnly = busy;
  $("login-password").readOnly = busy;
}

function setPasswordVisible(visible) {
  const btn = $("login-password-toggle");
  $("login-password").type = visible ? "text" : "password";
  btn.setAttribute("aria-pressed", String(visible));
  btn.setAttribute("aria-label", visible ? "隐藏密码" : "显示密码");
  btn.title = visible ? "隐藏密码" : "显示密码";
  $("login-password-icon").innerHTML = visible ? ICONS.eyeOff : ICONS.eye;
}

async function onLoginSubmit(ev) {
  ev.preventDefault();
  if ($("login-submit").disabled) return;
  clearErrors();
  const username = $("login-username").value.trim();
  const password = $("login-password").value;
  if (!username) {
    setFieldError("username", "请输入账号");
    return $("login-username").focus();
  }
  if (!password) {
    setFieldError("password", "请输入密码");
    return $("login-password").focus();
  }

  setBusy(true);
  let res;
  try {
    res = await api.login({ username, password, place: PLACE });
  } catch {
    setBusy(false);
    $("login-error").textContent = "无法连接后端服务. 请确认后端已启动后重试.";
    return;
  }
  setBusy(false);

  if (res.error) {
    $("login-error").textContent = `${res.error.problem} ${res.error.next_step}`;
    $("login-password").value = "";
    $("login-password").focus();
    return;
  }

  localStorage.setItem(LAST_USER_KEY, username);
  if (res.session.mode === "watch") return openInUseDialog(res);
  completeLogin(res, "ok", `已登录 ${res.session.account}.`);
}

function completeLogin(res, level, text) {
  state.token = res.token;
  state.session = res.session;
  state.connected = true;
  state.warnedExpiry = false;
  state.log = [];
  state.logFilter = "all";
  sessionStorage.setItem(TOKEN_KEY, res.token);
  addLog(level, text);
  go(`#/${parseHash().params.get("next") || "capture"}`);
}

// -- 账号已在另一处登录 -------------------------------------------------------------

function openInUseDialog(res) {
  const { session } = res;
  const other = session.occupied_by;
  state.pendingLogin = res;
  $("in-use-account").textContent = session.account;
  $("in-use-grace").textContent = formatDuration(session.grace_s);
  fillFacts($("in-use-facts"), [
    ["登录时间", dayTime(other.created_at)],
    ["来源", placeLine(other)],
    ["状态", presenceNode(other)],
  ]);
  $("in-use-dialog").showModal();
  $("in-use-watch").focus();
}

function enterReadOnly() {
  const res = state.pendingLogin;
  state.pendingLogin = null;
  $("in-use-dialog").close();
  const other = res.session.occupied_by;
  completeLogin(res, "warn", `账号 ${res.session.account} 已在另一处登录 (${other.ip}). 本处为只读观看.`);
}

// 换个账号, 右上角叉号, Esc, 点遮罩: 丢弃刚建立的只读会话, 回到表单.
function switchAccount() {
  const res = state.pendingLogin;
  state.pendingLogin = null;
  if ($("in-use-dialog").open) $("in-use-dialog").close();
  if (res) api.logout(res.token).catch(() => {});
  $("login-password").value = "";
  $("login-username").focus();
  $("login-username").select();
}

// -- 登录后的外壳 -------------------------------------------------------------------

let nav;

function showApp(page) {
  document.title = `${page.label} · ${APP_NAME}`;
  if (state.view !== "app") {
    state.view = "app";
    $("login-view").hidden = true;
    $("app-view").hidden = false;
  }
  nav.setCurrent(page.id);
  $("page-title").textContent = `${page.label} (页面内容示意)`;
  $("page-desc").textContent = page.desc;
  renderSession();
  renderLog();
}

function renderSession() {
  const s = state.session;
  if (!s) return;
  const watch = s.mode === "watch";

  // 顶部栏状态
  $("conn-pill").hidden = state.connected;
  $("watch-pill").hidden = !watch;
  const occupy = $("occupy-btn");
  occupy.disabled = !s.account_free || state.occupying;
  occupy.classList.toggle("is-busy", state.occupying);
  occupy.innerHTML = state.occupying ? '<span class="spin spin--sm" aria-hidden="true"></span>处理中…' : "在此处操作";
  if (watch && !s.account_free && s.occupied_by) {
    occupy.title = `账号 ${s.account} 正在另一处操作 (登录于 ${hm(s.occupied_by.created_at)}, ${s.occupied_by.ip}). 对方退出, 被服务端下线或离线 ${formatDuration(s.grace_s)}后可在此处操作.`;
  } else {
    occupy.title = `在此处获得账号 ${s.account} 的操作权`;
  }

  // 账号按钮与菜单
  const initial = s.account.slice(0, 1).toUpperCase();
  $("account-avatar").textContent = initial;
  $("account-menu-avatar").textContent = initial;
  $("account-name").textContent = s.account;
  $("account-btn").title = `${s.account} · ${s.display_name}`;
  $("account-menu-name").textContent = s.account;
  $("account-menu-display").textContent = s.display_name;
  fillFacts($("account-facts"), [
    ["本处状态", modeTagNode(watch)],
    ["登录时间", dayTime(s.created_at)],
    ["到期时间", dayTime(s.expires_at)],
  ]);

  // 页面内容示意: 只读时写操作置灰并就近无框说明原因 (DESIGN.md §5 / §6.2).
  const reason = watch ? `只读观看: 账号 ${s.account} 已在另一处操作.` : "";
  $("demo-action").disabled = watch;
  $("demo-action").title = reason;
  $("demo-action-reason").textContent = reason;
}

// -- 最近操作 (对齐 capture/prototype/view/log.js) --------------------------------

function syncLogFade() {
  const list = $("log-list");
  if (!list) return;
  const rows = [...list.children].slice(0, LOG_VISIBLE);
  const height = rows.reduce((sum, row) => sum + row.offsetHeight, 0);
  list.style.maxHeight = height ? `${Math.max(108, height)}px` : "";
  const more = list.scrollHeight - list.clientHeight - list.scrollTop > 1;
  list.classList.toggle("is-more", more);
  list.classList.toggle("is-scrolled", list.scrollTop > 1);
}

function renderLog() {
  const nWarn = state.log.filter((e) => e.level === "warn").length;
  const nErr = state.log.filter((e) => e.level === "error").length;
  const nAttn = nWarn + nErr;

  const sum = $("lg-sum");
  sum.innerHTML =
    `共 ${state.log.length} 条` +
    (nErr ? `<span class="lg-sum__n lg-sum__n--error">${nErr} 错误</span>` : "") +
    (nWarn ? `<span class="lg-sum__n lg-sum__n--warn">${nWarn} 警告</span>` : "");

  const filterEl = $("lg-filter");
  const filters = [
    { key: "all", label: "全部" },
    { key: "attn", label: `警告与错误${nAttn ? ` ${nAttn}` : ""}` },
  ];
  filterEl.replaceChildren(
    ...filters.map((f) => {
      const btn = document.createElement("button");
      const active = state.logFilter === f.key;
      btn.type = "button";
      btn.className = "chip";
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", String(active));
      btn.tabIndex = active ? 0 : -1;
      btn.dataset.filter = f.key;
      btn.textContent = f.label;
      return btn;
    }),
  );

  const rows = state.logFilter === "attn" ? state.log.filter((e) => e.level === "warn" || e.level === "error") : state.log;
  const list = $("log-list");
  if (!rows.length) {
    const li = document.createElement("li");
    li.className = "lg-empty";
    li.textContent = state.log.length ? "没有警告或错误" : "暂无操作";
    list.replaceChildren(li);
  } else {
    list.replaceChildren(
      ...rows.map((e) => {
        const li = document.createElement("li");
        li.className = `lg-row lg-row--${e.level}`;
        const time = new Date(e.at);
        li.innerHTML = `<time class="lg-t"></time><span class="lg-lv"></span><span class="lg-who">账号</span><span class="lg-text"></span>`;
        li.querySelector(".lg-t").textContent = `${hm(time)}:${pad(time.getSeconds())}`;
        li.querySelector(".lg-lv").textContent = LEVELS[e.level] || LEVELS.info;
        li.querySelector(".lg-text").textContent = e.text;
        return li;
      }),
    );
  }
  syncLogFade();
}

function buildHeaderStatus() {
  const box = $("header-status");
  box.innerHTML = `
    <span class="pill" id="conn-pill" role="status" hidden>
      <span class="sb-dot sb-dot--warn" aria-hidden="true"></span>
      <span class="pill__msg">后端连接中断, 正在重连…</span>
    </span>
    <span class="pill" id="watch-pill" role="status" hidden>
      <span class="sb-dot sb-dot--warn" aria-hidden="true"></span>
      <span class="pill__msg">只读观看<span class="pill__detail"> (本账号已在另一处登录)</span></span>
      <button class="btn btn--primary btn--xs" id="occupy-btn" type="button">在此处操作</button>
    </span>`;
  $("occupy-btn").addEventListener("click", onOccupy);
}

async function onOccupy() {
  state.occupying = true;
  renderSession();
  let res;
  try {
    res = await api.occupy(state.token);
  } catch {
    res = { error: { object: "后端服务", problem: "无法连接.", next_step: "请确认后端已启动后重试." } };
  }
  state.occupying = false;
  if (res.error?.status === 401) return leaveToLogin(errorReason(res.error.code));
  if (res.error) {
    addLog("error", `${res.error.object} ${res.error.problem} ${res.error.next_step}`);
  } else {
    state.session = res.session;
    addLog("ok", `已在此处获得账号 ${res.session.account} 的操作权.`);
  }
  renderSession();
}

// -- 账号菜单与退出 -----------------------------------------------------------------

function openAccountMenu() {
  $("account-menu").hidden = false;
  $("account-btn").setAttribute("aria-expanded", "true");
  $("account-logout").focus();
}

function closeAccountMenu({ restoreFocus = false } = {}) {
  if ($("account-menu").hidden) return;
  $("account-menu").hidden = true;
  $("account-btn").setAttribute("aria-expanded", "false");
  if (restoreFocus) $("account-btn").focus();
}

function onLogoutClick() {
  closeAccountMenu();
  if (state.session?.mode === "active") {
    $("logout-dialog").showModal();
    // 遵循 capture/design.md §7.4: 确认类弹窗初始焦点在右上角关闭叉号, 防按 Enter 误触发.
    $("logout-close").focus();
  } else {
    doLogout();
  }
}

async function doLogout() {
  if ($("logout-dialog").open) $("logout-dialog").close();
  try {
    await api.logout(state.token);
  } catch {
    addLog("error", "后端服务 无法连接, 退出登录失败. 请确认后端已启动后重试.");
    return;
  }
  leaveToLogin("logout");
}

// -- 状态同步 (正式实现为实时状态流推送) ------------------------------------------------

async function poll() {
  renderDemoState();
  if (!state.token || !state.session) return;
  let res;
  try {
    res = await api.session(state.token);
  } catch {
    if (state.connected) {
      state.connected = false;
      renderSession();
    }
    return;
  }
  if (!state.token) return; // 期间已退出
  state.connected = true;
  if (res.error) return leaveToLogin(errorReason(res.error.code));
  const prev = state.session;
  state.session = res.session;
  logTransitions(prev, res.session);
  renderSession();
}

function logTransitions(prev, next) {
  const acc = next.account;
  if (prev.mode === "active" && next.mode === "watch") {
    addLog("warn", `账号 ${acc} 已在另一处开始操作 (${next.occupied_by?.ip ?? "未知来源"}). 本处转为只读观看.`);
  } else if (prev.mode === "watch" && next.mode === "active") {
    addLog("ok", `已恢复账号 ${acc} 的操作权.`);
  } else if (next.mode === "watch" && !prev.account_free && next.account_free) {
    const msg =
      next.release_reason === "kicked"
        ? `账号 ${acc} 在另一处已被服务端下线. 可点「在此处操作」开始操作.`
        : `账号 ${acc} 在另一处已退出或离线. 可点「在此处操作」开始操作.`;
    addLog("info", msg);
  }
  if (next.mode === "active") {
    const known = new Set(prev.mode === "active" ? prev.others.map((w) => w.session_id) : []);
    for (const w of next.others) {
      if (!known.has(w.session_id)) addLog("info", `账号 ${acc} 在另一处 (${w.ip}) 以只读方式登录.`);
    }
  }
  const left = next.expires_at - Date.now();
  if (left <= EXPIRY_WARN_MS && !state.warnedExpiry) {
    state.warnedExpiry = true;
    addLog("warn", `登录将在 ${Math.max(1, Math.round(left / 60000))} 分钟后 (${hm(next.expires_at)}) 到期. 到期后需重新登录, 板端录制不受影响.`);
  }
}

// 页面加载: 有令牌先确认会话是否仍有效, 再决定进入页面还是登录页.
async function restoreSession() {
  if (!state.token) return;
  try {
    const res = await api.session(state.token);
    if (res.error) {
      const reason = errorReason(res.error.code);
      state.token = null;
      sessionStorage.removeItem(TOKEN_KEY);
      if (parseHash().path !== "login") history.replaceState(null, "", `#/login?reason=${reason}&next=${currentPageId()}`);
      return;
    }
    state.session = res.session;
    addLog(
      res.session.mode === "watch" ? "warn" : "info",
      res.session.mode === "watch" ? `本处为只读观看: 账号 ${res.session.account} 已在另一处操作.` : `已恢复登录 ${res.session.account}.`,
    );
  } catch {
    // 后端不可达时保留令牌, 停在登录页; 恢复后重新打开页面即可.
    state.token = null;
  }
}

// -- 演示面板 -----------------------------------------------------------------------

function renderDemoState() {
  const d = demo.state();
  $("demo-backend-down").checked = d.backendDown;
  $("demo-short-grace").checked = d.graceS !== demo.DEFAULT_GRACE_S;
  $("demo-sim-state").textContent = d.sim
    ? `(${d.sim.online ? "在线" : "离线"}${d.sim.holding ? ", 占用中" : ""})`
    : "(未登录)";
}

function onDemo(action) {
  switch (action) {
    case "expireSoon":
      if (state.token) demo.expireIn(state.token, EXPIRY_WARN_MS - 1000);
      break;
    case "expireNow":
      if (state.token) demo.expireIn(state.token, -1);
      break;
    case "kickSelf":
      if (state.token) demo.kickSelf(state.token);
      break;
    case "reset":
      demo.reset();
      localStorage.removeItem(LAST_USER_KEY);
      state.log = [];
      state.logFilter = "all";
      state.view = null;
      if (state.token) leaveToLogin("invalid");
      else go("#/login");
      break;
    default:
      demo[action]();
  }
  poll();
}

// -- 初始化 -----------------------------------------------------------------------

function bind() {
  $("login-form").addEventListener("submit", onLoginSubmit);
  for (const name of ["username", "password"]) {
    $(`login-${name}`).addEventListener("input", () => {
      setFieldError(name, "");
      $("login-error").textContent = "";
    });
  }
  const capsHint = (ev) => {
    if (ev.getModifierState) $("login-caps").hidden = !ev.getModifierState("CapsLock");
  };
  $("login-password").addEventListener("keydown", capsHint);
  $("login-password").addEventListener("keyup", capsHint);
  $("login-password").addEventListener("blur", () => { $("login-caps").hidden = true; });
  $("login-password-toggle").addEventListener("click", () => {
    setPasswordVisible($("login-password").type === "password");
    $("login-password").focus();
  });

  const inUse = $("in-use-dialog");
  $("in-use-watch").addEventListener("click", enterReadOnly);
  $("in-use-switch").addEventListener("click", switchAccount);
  $("in-use-close").addEventListener("click", switchAccount);
  inUse.addEventListener("cancel", (ev) => { ev.preventDefault(); switchAccount(); });
  inUse.addEventListener("click", (ev) => { if (ev.target === inUse) switchAccount(); });

  const logoutDlg = $("logout-dialog");
  const closeLogout = () => {
    if (logoutDlg.open) logoutDlg.close();
    $("account-btn").focus();
  };
  $("logout-confirm").addEventListener("click", doLogout);
  $("logout-close").addEventListener("click", closeLogout);
  logoutDlg.addEventListener("cancel", (ev) => { ev.preventDefault(); closeLogout(); });
  logoutDlg.addEventListener("click", (ev) => { if (ev.target === logoutDlg) closeLogout(); });

  $("account-btn").addEventListener("click", () => {
    if ($("account-menu").hidden) openAccountMenu();
    else closeAccountMenu();
  });
  $("account-logout").addEventListener("click", onLogoutClick);
  document.addEventListener("click", (ev) => {
    if (!$("account").contains(ev.target)) closeAccountMenu();
  });
  $("account").addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeAccountMenu({ restoreFocus: true });
  });

  // 最近操作筛选 (支持点击与左右方向键切换)
  $("lg-filter").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-filter]");
    if (!btn) return;
    state.logFilter = btn.dataset.filter;
    renderLog();
  });
  $("lg-filter").addEventListener("keydown", (ev) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(ev.key)) return;
    ev.preventDefault();
    state.logFilter = state.logFilter === "all" ? "attn" : "all";
    renderLog();
    $("lg-filter").querySelector(`[data-filter="${state.logFilter}"]`)?.focus();
  });
  $("log-list").addEventListener("scroll", syncLogFade);
  addEventListener("resize", syncLogFade);

  $("demo-action").addEventListener("click", () => addLog("info", "已发送「开始任务」(示意)."));

  $("demo-toggle").addEventListener("click", () => {
    const panel = $("demo-panel");
    const collapsed = panel.dataset.collapsed === "true";
    panel.dataset.collapsed = String(!collapsed);
    $("demo-toggle").setAttribute("aria-expanded", String(collapsed));
    $("demo-toggle-label").textContent = collapsed ? "收起演示面板" : "演示面板";
  });

  for (const btn of document.querySelectorAll("[data-demo]")) {
    btn.addEventListener("click", () => onDemo(btn.dataset.demo));
  }
  $("demo-backend-down").addEventListener("change", (ev) => { demo.setBackendDown(ev.target.checked); poll(); });
  $("demo-short-grace").addEventListener("change", (ev) => {
    demo.setGrace(ev.target.checked ? 5 : demo.DEFAULT_GRACE_S);
    poll();
  });

  addEventListener("hashchange", render);
  // 其他标签页改变了共享状态时立即同步.
  addEventListener("storage", (ev) => { if (ev.key === STORAGE_KEY) poll(); });
}

async function main() {
  createBrand($("brand"), {
    logoSrc: "../../../assets/logo/logo矢量_蓝色.svg",
    href: PAGES[0].href,
    label: PAGES[0].label,
    onNavigate: () => go(PAGES[0].href),
  });
  nav = createSideNav($("side-nav"), {
    items: PAGES,
    current: currentPageId(),
    onNavigate: (id) => go(PAGES.find((p) => p.id === id).href),
  });
  buildHeaderStatus();
  setPasswordVisible(false);
  bind();
  await restoreSession();
  render();
  renderDemoState();
  setInterval(poll, POLL_MS);
}

main();
