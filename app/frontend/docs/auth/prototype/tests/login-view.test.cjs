const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

async function setup(overrides = {}) {
  const elements = new Map();
  const timers = new Map();
  const values = new Map();
  let timerId = 0;
  let focused;
  function $(id) {
    if (!elements.has(id)) {
      const handlers = new Map();
      elements.set(id, {
        hidden: false, disabled: false, readOnly: false, open: false,
        value: "", textContent: "", type: "password", attributes: {},
        classList: { toggle() {} },
        setAttribute(key, value) { this.attributes[key] = value; },
        addEventListener(name, fn) { handlers.set(name, fn); },
        emit(name, event = {}) { return handlers.get(name)?.({ preventDefault() {}, ...event }); },
        focus() { focused = id; },
        select() {},
        showModal() { this.open = true; },
        close() { this.open = false; },
      });
    }
    return elements.get(id);
  }
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
  const context = vm.createContext({
    window: {}, localStorage: storage, sessionStorage: storage,
    setTimeout(fn, ms) { const id = ++timerId; timers.set(id, { fn, ms }); return id; },
    clearTimeout(id) { timers.delete(id); },
  });
  for (const name of ["config", "format", "auth"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, `../src/${name}.js`), "utf8"), context);
  }
  const LP = context.window.LoginPrototype;
  LP.dom = {
    $, fillFacts: (el, rows) => { el.rows = rows; },
    statusNode: (base, tone, text) => ({ base, tone, text }),
    renderBusy: (el, busy, label, busyLabel) => { el.textContent = busy ? busyLabel : label; },
    isBackdropClick: (event) => Boolean(event.backdrop),
  };
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/login-view.js"), "utf8"), context);
  const initial = {
    session_id: "watcher", account: "admin", display_name: "管理员",
    created_at: Date.now(), expires_at: Date.now() + 3600000,
    mode: "watch", account_free: false, grace_s: 300, others: [],
    occupied_by: {
      session_id: "holder", ip: "192.168.1.23", agent: "Chrome · Windows",
      created_at: Date.now(), last_seen_at: Date.now() - 25000, online: true,
    },
    ...overrides,
  };
  const calls = { login: 0, inspect: 0, logout: 0, occupy: 0 };
  const api = {
    login: async () => { calls.login += 1; return { token: "pending-token", session: initial }; },
    session: async () => { calls.inspect += 1; return { session: initial }; },
    logout: async () => { calls.logout += 1; return { ok: true }; },
    occupy: async () => { calls.occupy += 1; },
  };
  const auth = LP.createAuth({ api, place: {}, onChange() {}, onLog() {}, onLeave() {} });
  const entered = [];
  const view = LP.createLoginView({
    auth,
    onLoggedIn(res, level, text) { auth.adopt(res); entered.push({ res, level, text }); view.hide(); },
  });
  $("login-view").hidden = true;
  view.show();
  $("login-username").value = "admin";
  $("login-password").value = "admin";
  await $("login-form").emit("submit");
  function tick() {
    assert.equal(timers.size, 1, "one pending check at a time");
    const [id, timer] = timers.entries().next().value;
    timers.delete(id);
    assert.equal(timer.ms, 1000);
    return timer.fn();
  }
  return { $, api, auth, initial, entered, calls, timers, tick, view, get focused() { return focused; } };
}

test("pending modal refreshes release and enters the latest snapshot without occupying", async () => {
  const s = await setup();
  assert.equal(s.$("in-use-state").textContent, "已在另一处登录");
  assert.equal(s.focused, "in-use-watch");
  assert.equal(s.auth.session, null);
  const released = { ...s.initial, account_free: true, occupied_by: null, release_reason: "logout" };
  s.api.session = async () => ({ session: released });
  await s.tick();
  assert.equal(s.$("in-use-state").textContent, "的操作权已释放");
  assert.equal(s.$("in-use-watch").textContent, "进入页面");
  assert.equal(s.$("in-use-facts").hidden, true);
  await s.$("in-use-watch").emit("click");
  assert.equal(s.entered[0].res.session, released);
  assert.equal(s.auth.session.mode, "watch");
  assert.match(s.entered[0].text, /操作权已释放/);
  assert.doesNotMatch(s.entered[0].text, /已在另一处登录/);
  assert.equal(s.calls.occupy, 0);
  assert.equal(s.timers.size, 0);
});

test("offline reservation and returning holder update the modal", async () => {
  const s = await setup({ occupied_by: {
    ip: "192.168.1.23", agent: "Chrome · Windows", online: false,
    created_at: Date.now(), last_seen_at: Date.now() - 25000,
  } });
  assert.equal(s.$("in-use-state").textContent, "的此前会话已离线");
  assert.match(s.$("in-use-description").textContent, /离线保留期/);
  assert.match(s.$("in-use-facts").rows[2][1].text, /离线 25 秒/);
  const online = { ...s.initial, occupied_by: { ...s.initial.occupied_by, online: true } };
  s.api.session = async () => ({ session: online });
  await s.tick();
  assert.equal(s.$("in-use-state").textContent, "已在另一处登录");
  assert.equal(s.$("in-use-facts").rows[2][1].text, "在线");
});

test("entering an offline reservation uses an accurate read-only log", async () => {
  const s = await setup();
  s.api.session = async () => ({ session: { ...s.initial, occupied_by: { ...s.initial.occupied_by, online: false } } });
  await s.tick();
  await s.$("in-use-watch").emit("click");
  assert.match(s.entered[0].text, /此前会话已离线/);
  assert.equal(s.calls.occupy, 0);
});

test("pending check shows network failure and recovers without losing the modal", async () => {
  const s = await setup();
  s.api.session = async () => { throw new Error("offline"); };
  await s.tick();
  assert.equal(s.$("in-use-dialog").open, true);
  assert.match(s.$("in-use-error").textContent, /无法更新账号占用状态/);
  s.api.session = async () => ({ session: s.initial });
  await s.tick();
  assert.equal(s.$("in-use-error").textContent, "");
});

for (const [code, notice] of [
  ["AUTH_SESSION_KICKED", /服务端下线/],
  ["AUTH_SESSION_EXPIRED", /已过期/],
  ["AUTH_REQUIRED", /已失效/],
]) {
  test(`${code} closes the pending modal and returns to the password`, async () => {
    const s = await setup();
    s.api.session = async () => ({ error: { status: 401, code } });
    await s.tick();
    assert.equal(s.$("in-use-dialog").open, false);
    assert.match(s.$("login-notice").textContent, notice);
    assert.equal(s.$("login-password").value, "");
    assert.equal(s.focused, "login-password");
    assert.equal(s.timers.size, 0);
    assert.equal(s.entered.length, 0);
  });
}

test("switch account waits for logout, prevents duplicate exits and blocks another login", async () => {
  const s = await setup();
  const request = deferred();
  s.api.logout = () => { s.calls.logout += 1; return request.promise; };
  const exit = s.$("in-use-switch").emit("click");
  assert.equal(s.$("login-submit").disabled, true);
  assert.equal(s.$("login-username").readOnly, true);
  assert.equal(s.$("in-use-watch").disabled, true);
  assert.equal(s.timers.size, 0);
  await s.$("login-form").emit("submit");
  await s.$("in-use-dialog").emit("cancel");
  await s.$("in-use-switch").emit("click");
  assert.equal(s.calls.login, 1);
  assert.equal(s.calls.logout, 1);
  request.resolve({ ok: true });
  await exit;
  assert.equal(s.$("in-use-dialog").open, false);
  assert.equal(s.$("login-submit").disabled, false);
  assert.equal(s.$("login-password").value, "");
  assert.equal(s.focused, "login-username");
  assert.equal(s.timers.size, 0);
});

test("failed switch keeps the session available for retry and preserves its error across checks", async () => {
  const s = await setup();
  s.api.logout = async () => { throw new Error("offline"); };
  await s.$("in-use-switch").emit("click");
  assert.equal(s.$("in-use-dialog").open, true);
  assert.match(s.$("in-use-error").textContent, /退出此前登录失败/);
  assert.equal(s.$("in-use-switch").disabled, false);
  await s.tick();
  assert.match(s.$("in-use-error").textContent, /退出此前登录失败/);
  s.api.logout = async () => ({ ok: true });
  await s.$("in-use-switch").emit("click");
  assert.equal(s.$("in-use-dialog").open, false);
  assert.equal(s.timers.size, 0);
});

for (const action of ["enter", "switch", "hide", "forget"]) {
  test(`in-flight checks cannot change the UI after ${action}`, async () => {
    const s = await setup();
    const request = deferred();
    s.api.session = () => request.promise;
    const check = s.tick();
    if (action === "enter") await s.$("in-use-watch").emit("click");
    else if (action === "switch") await s.$("in-use-switch").emit("click");
    else s.view[action]();
    request.resolve({ error: { status: 401, code: "AUTH_SESSION_KICKED" } });
    await check;
    assert.equal(s.$("in-use-dialog").open, false);
    assert.equal(s.$("login-notice").textContent, "");
    assert.equal(s.timers.size, 0);
    assert.equal(s.entered.length, action === "enter" ? 1 : 0);
  });
}

test("an older check cannot overwrite the dialog after a failed switch", async () => {
  const s = await setup();
  const request = deferred();
  s.api.session = () => request.promise;
  const check = s.tick();
  s.api.logout = async () => { throw new Error("offline"); };
  await s.$("in-use-switch").emit("click");
  request.resolve({ error: { status: 401, code: "AUTH_SESSION_KICKED" } });
  await check;
  assert.equal(s.$("in-use-dialog").open, true);
  assert.match(s.$("in-use-error").textContent, /退出此前登录失败/);
  assert.equal(s.timers.size, 1);
});

for (const [element, event, details] of [
  ["in-use-close", "click", {}],
  ["in-use-dialog", "cancel", {}],
  ["in-use-dialog", "click", { backdrop: true }],
]) {
  test(`${element} ${event} waits for the same logout flow`, async () => {
    const s = await setup();
    const request = deferred();
    s.api.logout = () => request.promise;
    const exit = s.$(element).emit(event, details);
    assert.equal(s.$("login-submit").disabled, true);
    request.resolve({ ok: true });
    // DOM event callbacks do not return their async work for Esc and backdrop.
    await exit;
    await new Promise(setImmediate);
    assert.equal(s.$("in-use-dialog").open, false);
  });
}
