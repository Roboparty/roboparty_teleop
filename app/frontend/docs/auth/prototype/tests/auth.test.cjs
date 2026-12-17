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

function setup() {
  const values = new Map();
  const context = vm.createContext({
    window: {},
    sessionStorage: {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: (key) => values.delete(key),
    },
  });
  for (const name of ["config", "format", "auth"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, `../src/${name}.js`), "utf8"), context);
  }
  const { createAuth, config } = context.window.LoginPrototype;
  const session = { account: "admin", mode: "active" };
  values.set(config.TOKEN_KEY, "saved-token");
  const calls = [];
  const changes = [];
  const logs = [];
  const leaves = [];
  const api = {
    session: async () => ({ session }),
    logout: async (token) => { calls.push(token); },
  };
  const auth = createAuth({
    api,
    place: {},
    onChange: () => changes.push(auth.loggingOut),
    onLog: (...entry) => logs.push(entry),
    onLeave: (reason) => leaves.push(reason),
  });
  return { auth, api, session, values, key: config.TOKEN_KEY, calls, changes, logs, leaves };
}

test("failed startup restore preserves the saved token and returns a visible failure reason", async () => {
  const s = setup();
  s.api.session = async () => { throw new Error("offline"); };
  assert.equal(await s.auth.restore(), "unavailable");
  assert.equal(s.values.get(s.key), "saved-token");
  assert.equal(s.auth.session, null);
  assert.equal(s.auth.token, null);
  assert.equal(s.logs.length, 0);
});

test("successful startup restore keeps the session", async () => {
  const s = setup();
  assert.equal(await s.auth.restore(), null);
  assert.equal(s.auth.session, s.session);
  assert.equal(s.auth.token, "saved-token");
});

test("expired startup session clears the saved token", async () => {
  const s = setup();
  s.api.session = async () => ({ error: { code: "AUTH_SESSION_EXPIRED" } });
  assert.equal(await s.auth.restore(), "expired");
  assert.equal(s.values.has(s.key), false);
});

test("logout exposes busy state and sends one request while pending", async () => {
  const s = setup();
  const pending = deferred();
  s.api.logout = (token) => { s.calls.push(token); return pending.promise; };
  const first = s.auth.logout();
  assert.equal(s.auth.loggingOut, true);
  await s.auth.logout();
  assert.deepEqual(s.calls, ["saved-token"]);
  assert.deepEqual(s.changes, [true]);
  pending.resolve({});
  await first;
  assert.deepEqual(s.leaves, ["logout"]);
  assert.equal(s.auth.loggingOut, false);
  assert.equal(s.auth.token, null);
  assert.equal(s.values.has(s.key), false);
});

test("logout failure clears busy state, keeps the session and permits retry", async () => {
  const s = setup();
  s.api.logout = async (token) => { s.calls.push(token); throw new Error("offline"); };
  await s.auth.restore();
  await s.auth.logout();
  assert.equal(s.auth.loggingOut, false);
  assert.equal(s.auth.session, s.session);
  assert.equal(s.values.get(s.key), "saved-token");
  assert.equal(s.logs.at(-1)[0], "error");
  assert.match(s.logs.at(-1)[1], /退出登录失败/);
  assert.deepEqual(s.changes, [true, false]);
  s.api.logout = async (token) => { s.calls.push(token); };
  await s.auth.logout();
  assert.deepEqual(s.calls, ["saved-token", "saved-token"]);
  assert.deepEqual(s.leaves, ["logout"]);
});

for (const outcome of ["success", "failure"]) {
  test(`old logout ${outcome} cannot alter a replacement session or its pending logout`, async () => {
    const s = setup();
    const old = deferred();
    const current = deferred();
    s.api.logout = (token) => token === "saved-token" ? old.promise : current.promise;
    const oldRequest = s.auth.logout();
    s.auth.adopt({ token: "new-token", session: s.session });
    const newRequest = s.auth.logout();
    if (outcome === "success") old.resolve({});
    else old.reject(new Error("offline"));
    await oldRequest;
    assert.equal(s.auth.token, "new-token");
    assert.equal(s.auth.loggingOut, true);
    assert.equal(s.logs.length, 0);
    assert.equal(s.leaves.length, 0);
    current.resolve({});
    await newRequest;
    assert.deepEqual(s.leaves, ["logout"]);
  });
}

test("logout without a token sends no request", async () => {
  const s = setup();
  s.auth.leave("expired");
  await s.auth.logout();
  assert.equal(s.calls.length, 0);
  assert.equal(s.auth.loggingOut, false);
});

test("inspecting a pending login uses its token without adopting it", async () => {
  const s = setup();
  await s.auth.restore();
  const pendingSession = { account: "admin", mode: "watch" };
  s.api.session = async (token) => {
    assert.equal(token, "pending-token");
    return { session: pendingSession };
  };
  const result = await s.auth.inspect({ token: "pending-token" });
  assert.equal(result.session, pendingSession);
  assert.equal(s.auth.session, s.session);
  assert.equal(s.auth.token, "saved-token");
  assert.equal(s.changes.length, 0);
});

test("discard returns the logout promise and preserves failure for the caller", async () => {
  const s = setup();
  const pending = deferred();
  s.api.logout = (token) => {
    assert.equal(token, "pending-token");
    return pending.promise;
  };
  const result = s.auth.discard({ token: "pending-token" });
  assert.equal(result, pending.promise);
  pending.reject(new Error("offline"));
  await assert.rejects(result, /offline/);
  assert.equal(s.auth.token, "saved-token");
  assert.equal(s.leaves.length, 0);
});
