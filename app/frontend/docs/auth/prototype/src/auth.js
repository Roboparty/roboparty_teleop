// 登录会话: 令牌保存, 恢复, 同步, 在此处操作与退出. 不访问 DOM, 通过回调通知外部:
//   onChange()          会话, 连接或处理中状态变化, 需要重绘
//   onLog(level, text)  需要写入「最近操作」
//   onLeave(reason)     会话已失效 (logout / expired / kicked / invalid), 需要回到登录页
// 正式实现中状态变化由实时状态流推送; 原型由外部定时调用 sync() 代替, 同时充当心跳.
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { TOKEN_KEY, EXPIRY_WARN_MS } = LP.config;
  const { hm, readOnlyReason } = LP.format;

  function leaveReason(code) {
    if (code === "AUTH_SESSION_EXPIRED") return "expired";
    if (code === "AUTH_SESSION_KICKED") return "kicked";
    return "invalid";
  }

  // 两次会话快照之间值得告诉用户的变化. 纯函数, 返回 [level, text] 列表.
  function describeTransitions(prev, next) {
    const acc = next.account;
    const out = [];
    if (prev.mode === "active" && next.mode === "watch") {
      out.push(["warn", `账号 ${acc} 已在另一处开始操作 (${next.occupied_by?.ip ?? "未知来源"}). 本处转为只读观看.`]);
    } else if (prev.mode === "watch" && next.mode === "active") {
      out.push(["ok", `已恢复账号 ${acc} 的操作权.`]);
    } else if (next.mode === "watch" && !prev.account_free && next.account_free) {
      const how = next.release_reason === "kicked" ? "已被服务端下线" : "已退出或离线";
      out.push(["info", `账号 ${acc} 在另一处${how}. 可点「在此处操作」开始操作.`]);
    }
    if (next.mode === "active") {
      const known = new Set(prev.mode === "active" ? prev.others.map((o) => o.session_id) : []);
      for (const o of next.others) {
        if (!known.has(o.session_id)) out.push(["info", `账号 ${acc} 在另一处 (${o.ip}) 以只读方式登录.`]);
      }
    }
    return out;
  }

  function expiryWarning(session) {
    const left = session.expires_at - Date.now();
    if (left > EXPIRY_WARN_MS) return null;
    return ["warn", `登录将在 ${Math.max(1, Math.round(left / 60000))} 分钟后 (${hm(session.expires_at)}) 到期. 到期后需重新登录, 板端录制不受影响.`];
  }

  function createAuth({ api, place, onChange, onLog, onLeave }) {
    let token = sessionStorage.getItem(TOKEN_KEY);
    let session = null;
    let connected = true;
    let occupying = false;
    let loggingOut = false;
    let warnedExpiry = false;

    function clear() {
      token = null;
      session = null;
      loggingOut = false;
      sessionStorage.removeItem(TOKEN_KEY);
    }

    function leave(reason) {
      clear();
      onLeave(reason);
    }

    return {
      get token() { return token; },
      get session() { return session; },
      get connected() { return connected; },
      get occupying() { return occupying; },
      get loggingOut() { return loggingOut; },

      /** 页面加载时确认已保存的会话. 返回失效或连接失败原因; 无令牌或恢复成功时返回 null. */
      async restore() {
        if (!token) return null;
        let res;
        try {
          res = await api.session(token);
        } catch {
          // 保留已保存的令牌, 登录页说明连接失败并引导刷新重试.
          token = null;
          return "unavailable";
        }
        if (res.error) {
          clear();
          return leaveReason(res.error.code);
        }
        session = res.session;
        if (session.mode === "watch") onLog("warn", `${readOnlyReason(session)} 本处为只读观看.`);
        else onLog("info", `已恢复登录 ${session.account}.`);
        return null;
      },

      /** POST /auth/login. 网络失败时抛出 api.NetworkError; 结果交给调用方决定是否 adopt(). */
      login: ({ username, password }) => api.login({ username, password, place }),

      /** 采用登录结果, 成为本处的当前会话. */
      adopt(res) {
        token = res.token;
        session = res.session;
        connected = true;
        occupying = false;
        loggingOut = false;
        warnedExpiry = false;
        sessionStorage.setItem(TOKEN_KEY, token);
      },

      /** 检查尚未采用的登录结果, 不改变页面的当前会话. */
      inspect: (res) => api.session(res.token),

      /** 丢弃未采用的登录结果. 调用方等待完成并展示失败, 避免与新登录交错. */
      discard: (res) => api.logout(res.token),

      async sync() {
        if (!token || !session) return;
        const asked = token;
        let res;
        try {
          res = await api.session(asked);
        } catch {
          if (connected) {
            connected = false;
            onChange();
          }
          return;
        }
        if (token !== asked) return; // 期间已退出或换了会话
        connected = true;
        if (res.error) return leave(leaveReason(res.error.code));
        const prev = session;
        session = res.session;
        for (const [level, text] of describeTransitions(prev, session)) onLog(level, text);
        const warning = warnedExpiry ? null : expiryWarning(session);
        if (warning) {
          warnedExpiry = true;
          onLog(...warning);
        }
        onChange();
      },

      /** POST /auth/occupy: 在此处操作. */
      async occupy() {
        occupying = true;
        onChange();
        let res;
        try {
          res = await api.occupy(token);
        } catch {
          res = { error: { object: "后端服务", problem: "无法连接.", next_step: "请确认后端已启动后重试." } };
        }
        occupying = false;
        if (res.error?.status === 401) return leave(leaveReason(res.error.code));
        if (res.error) {
          onLog("error", `${res.error.object} ${res.error.problem} ${res.error.next_step}`);
        } else {
          session = res.session;
          onLog("ok", `已在此处获得账号 ${session.account} 的操作权.`);
        }
        onChange();
      },

      async logout() {
        if (loggingOut || !token) return;
        const asked = token;
        loggingOut = true;
        onChange();
        try {
          await api.logout(asked);
          if (token === asked) leave("logout");
        } catch {
          if (token === asked) onLog("error", "后端服务 无法连接, 退出登录失败. 请确认后端已启动后重试.");
        } finally {
          // 会话可能在等待期间到期或被替换, 旧请求不得影响新会话.
          if (token === asked) {
            loggingOut = false;
            onChange();
          }
        }
      },

      /** 不经后端直接作废本处会话 (演示面板重置数据时使用). */
      leave,
    };
  }

  LP.leaveReason = leaveReason;
  LP.createAuth = createAuth;
})();
