// 登录原型的模拟后端. 状态存在 localStorage, 同一浏览器的多个标签页共享, 便于用两个标签页演示 "同一账号在两处登录".
// 原型中每个标签页视作一处独立登录 (令牌存在 sessionStorage); 正式实现中一个浏览器是一处, 令牌放在 HttpOnly Cookie.
// 接口与 SessionView 字段与 app/backend/docs/auth.md 一致 (时间用毫秒时间戳), 只是把 HTTP 换成了函数调用.
(() => {
  const KEY = "rp-login-prototype-v2";
  const SESSION_TTL_MS = 12 * 3600 * 1000;
  const DEFAULT_GRACE_S = 300; // 5 分钟, 可配置 (RP_APP_AUTH_SEAT_GRACE_S)
  const LATENCY_MS = 450;
  const PRESENCE_WINDOW_MS = 5000; // 最近一次心跳在此时间内显示为 "在线"

  // 本期唯一账号. 正式实现由账号提供方 (AccountProvider) 校验, 将来换成账号管理平台.
  const ACCOUNTS = { admin: { password: "admin", display_name: "管理员" } };

  const SIM_PLACE = { ip: "192.168.1.23", agent: "Chrome · Windows" };

  const now = () => Date.now();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const rid = (p) => `${p}_${Math.random().toString(36).slice(2, 10)}`;

  function fresh() {
    return { sessions: {}, seats: {}, releaseReasons: {}, graceS: DEFAULT_GRACE_S, backendDown: false };
  }
  function load() {
    try {
      return { ...fresh(), ...JSON.parse(localStorage.getItem(KEY)) };
    } catch {
      return fresh();
    }
  }
  function save(db) {
    localStorage.setItem(KEY, JSON.stringify(db));
  }

  const err = (status, code, object, problem, next_step) => ({ status, code, object, problem, next_step });
  const ERR = {
    invalid: () => err(401, "AUTH_INVALID_CREDENTIALS", "账号", "账号或密码错误.", "请检查后重试."),
    required: () => err(401, "AUTH_REQUIRED", "登录", "尚未登录或登录已失效.", "请重新登录."),
    expired: () => err(401, "AUTH_SESSION_EXPIRED", "登录", "登录已过期.", "请重新登录."),
    kicked: () => err(401, "AUTH_SESSION_KICKED", "登录", "当前登录已被服务端下线.", "请重新登录."),
  };
  class NetworkError extends Error {}

  // -- 占用判定 ---------------------------------------------------------------

  const alive = (s) => Boolean(s && !s.revoked_at && s.expires_at > now());
  function online(db, s) {
    if (s.simulated && s.sim_online) s.last_seen = now(); // 模拟的另一处保持在线, 直到演示面板让它离线
    return now() - s.last_seen <= db.graceS * 1000;
  }
  // 账号的有效占用者: 会话有效且在线. 离线超过宽限的占用者不再算占用, 但仍记为 "最后的占用者", 它重连时自动恢复.
  function seatHolder(db, account) {
    const sid = db.seats[account];
    const s = db.sessions[sid];
    if (!s) return null;
    if (s.revoked_at) {
      delete db.seats[account];
      db.releaseReasons[account] = s.revoked_reason === "kicked" ? "kicked" : "logout";
      return null;
    }
    if (s.expires_at <= now()) {
      delete db.seats[account];
      db.releaseReasons[account] = "expired";
      return null;
    }
    if (!online(db, s)) {
      db.releaseReasons[account] = "offline";
      return null;
    }
    return s;
  }

  function placeOf(s) {
    return {
      session_id: s.id,
      ip: s.ip,
      agent: s.agent,
      created_at: s.created_at,
      online: now() - s.last_seen <= PRESENCE_WINDOW_MS,
      last_seen_at: s.last_seen,
    };
  }

  function view(db, s) {
    const holder = seatHolder(db, s.account);
    const mode = holder && holder.id === s.id ? "active" : "watch";
    const others = Object.values(db.sessions).filter(
      (o) => o.id !== s.id && o.account === s.account && alive(o) && online(db, o),
    );
    return {
      session_id: s.id,
      account: s.account,
      display_name: s.display_name,
      created_at: s.created_at,
      expires_at: s.expires_at,
      mode,
      occupied_by: mode === "watch" && holder ? placeOf(holder) : null,
      account_free: !holder,
      release_reason: holder ? null : db.releaseReasons[s.account] || null,
      grace_s: db.graceS,
      // 仅 active 时给出, 供 "同账号在另一处以只读方式登录" 提醒使用.
      others: mode === "active" ? others.map(placeOf) : [],
    };
  }

  function requireSession(db, token, { touch = true } = {}) {
    const s = db.sessions[token];
    if (!s) return { error: ERR.required() };
    if (s.revoked_at) return { error: s.revoked_reason === "kicked" ? ERR.kicked() : ERR.required() };
    if (s.expires_at <= now()) return { error: ERR.expired() };
    if (touch) s.last_seen = now();
    return { session: s };
  }

  function revokeSession(db, s, reason) {
    if (!s || s.revoked_at) return;
    s.revoked_at = now();
    s.revoked_reason = reason;
    if (db.seats[s.account] === s.id) {
      delete db.seats[s.account];
      db.releaseReasons[s.account] = reason;
    }
  }

  // -- 接口 -------------------------------------------------------------------

  async function call(fn, { latency = LATENCY_MS } = {}) {
    if (latency) await sleep(latency);
    const db = load();
    if (db.backendDown) throw new NetworkError("backend unreachable");
    const result = fn(db);
    save(db);
    return result;
  }

  const api = {
    NetworkError,

    /** POST /api/v1/auth/login */
    login: ({ username, password, place }) =>
      call((db) => {
        const account = String(username).trim();
        const record = ACCOUNTS[account];
        if (!record || record.password !== password) return { error: ERR.invalid() };
        const s = {
          id: rid("ses"),
          account,
          display_name: record.display_name,
          created_at: now(),
          expires_at: now() + SESSION_TTL_MS,
          last_seen: now(),
          ip: place.ip,
          agent: place.agent,
        };
        db.sessions[s.id] = s;
        if (!seatHolder(db, account)) {
          db.seats[account] = s.id;
          db.releaseReasons[account] = null;
        }
        return { token: s.id, session: view(db, s) };
      }),

    /** GET /api/v1/auth/session (正式实现中由实时状态流推送, 原型用轮询代替). */
    session: (token) =>
      call(
        (db) => {
          const { session, error } = requireSession(db, token);
          if (error) return { error };
          // 最后的占用者重连 (requireSession 已刷新心跳): 自动恢复占用.
          if (db.seats[session.account] === session.id) db.releaseReasons[session.account] = null;
          return { session: view(db, session) };
        },
        { latency: 0 },
      ),

    /** POST /api/v1/auth/occupy: 在此处操作. */
    occupy: (token) =>
      call((db) => {
        const { session, error } = requireSession(db, token);
        if (error) return { error };
        const holder = seatHolder(db, session.account);
        if (holder && holder.id !== session.id) {
          return {
            error: err(409, "ACCOUNT_IN_USE", `账号 ${session.account}`, `已被另一处占用 (${holder.ip}).`, "请等待对方退出后重试."),
          };
        }
        db.seats[session.account] = session.id;
        db.releaseReasons[session.account] = null;
        return { session: view(db, session) };
      }),

    /** POST /api/v1/auth/logout */
    logout: (token) =>
      call((db) => {
        revokeSession(db, db.sessions[token], "logout");
        return { ok: true };
      }),
  };

  // -- 演示面板专用, 不属于前端接口 -----------------------------------------------

  function mutate(fn) {
    const db = load();
    fn(db);
    save(db);
  }
  function simSession(db) {
    return Object.values(db.sessions).find((s) => s.simulated && alive(s));
  }

  function createSim(db) {
    const s = {
      id: rid("sim"),
      account: "admin",
      display_name: ACCOUNTS.admin.display_name,
      created_at: now(),
      expires_at: now() + SESSION_TTL_MS,
      last_seen: now(),
      ...SIM_PLACE,
      simulated: true,
      sim_online: true,
    };
    db.sessions[s.id] = s;
    if (!seatHolder(db, s.account)) {
      db.seats[s.account] = s.id;
      db.releaseReasons[s.account] = null;
    }
    return s;
  }

  const demo = {
    DEFAULT_GRACE_S,
    state: () => {
      const db = load();
      const sim = simSession(db);
      return {
        backendDown: db.backendDown,
        graceS: db.graceS,
        sim: sim ? { online: sim.sim_online, holding: db.seats[sim.account] === sim.id } : null,
      };
    },
    /** 另一处登录 admin (已登录则恢复在线): 账号空闲则占用, 否则以只读方式登录. */
    simLogin: () =>
      mutate((db) => {
        const s = simSession(db);
        if (!s) return createSim(db);
        s.sim_online = true;
        s.last_seen = now();
      }),
    /** 另一处点「在此处操作」接手账号 (相当于本处离线超过宽限期间被接手). */
    simTakeover: () =>
      mutate((db) => {
        const s = simSession(db) || createSim(db);
        s.sim_online = true;
        s.last_seen = now();
        db.seats[s.account] = s.id;
        db.releaseReasons[s.account] = null;
      }),
    simOffline: () =>
      mutate((db) => {
        const s = simSession(db);
        if (!s) return;
        s.sim_online = false;
        s.last_seen = now() - (db.graceS + 1) * 1000;
        db.releaseReasons[s.account] = "offline";
      }),
    simLogout: () =>
      mutate((db) => {
        revokeSession(db, simSession(db), "logout");
      }),
    /** 模拟服务端主动踢出另一处会话 (对应 POST /api/v1/admin/auth/kick). */
    kickSim: () =>
      mutate((db) => {
        revokeSession(db, simSession(db), "kicked");
      }),
    /** 模拟服务端主动踢出本处会话 (对应 POST /api/v1/admin/auth/kick). */
    kickSelf: (token) =>
      mutate((db) => {
        revokeSession(db, db.sessions[token], "kicked");
      }),
    expireIn: (token, ms) =>
      mutate((db) => {
        const s = db.sessions[token];
        if (s) s.expires_at = now() + ms;
      }),
    setBackendDown: (down) => mutate((db) => { db.backendDown = down; }),
    setGrace: (s) => mutate((db) => { db.graceS = s; }),
    reset: () => localStorage.removeItem(KEY),
  };

  window.MockAuthBackend = { api, demo, STORAGE_KEY: KEY };
})();
