// 登录页: 原因提示, 登录表单 (校验, 处理中, 密码显示切换, 大写锁定提示) 与 "账号已在另一处登录" 弹窗.
// 登录成功后调用 onLoggedIn(res, level, text), 由外部采用会话并跳转.
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { ICONS, LAST_USER_KEY, LOGIN_NOTICES, POLL_MS } = LP.config;
  const { dayTime, formatDuration, placeLine, readOnlyReason } = LP.format;
  const { $, fillFacts, statusNode, renderBusy, isBackdropClick } = LP.dom;

  function presenceNode(p) {
    const text = p.online ? "在线" : `离线 ${formatDuration(Math.max(1, (Date.now() - p.last_seen_at) / 1000))}`;
    return statusNode("kv__status", p.online ? "ok" : "warn", text);
  }

  function createLoginView({ auth, onLoggedIn }) {
    const view = $("login-view");
    const user = $("login-username");
    const pass = $("login-password");
    const submit = $("login-submit");
    const formError = $("login-error");
    const inUse = $("in-use-dialog");
    let pending = null; // 只读登录结果, 等待用户在弹窗中选择
    let pendingTimer = null;
    let switching = null;
    let pendingCheck = 0;
    let exitError = "";

    function stopPending() {
      pendingCheck += 1;
      clearTimeout(pendingTimer);
      pendingTimer = null;
      pending = null;
      switching = null;
      if (inUse.open) inUse.close();
    }

    function showNotice(reason) {
      const notice = LOGIN_NOTICES[reason];
      const el = $("login-notice");
      el.hidden = !notice;
      el.textContent = notice ? notice.text : "";
      el.classList.toggle("login__notice--warn", Boolean(notice?.warn));
    }

    // -- 表单 --

    function setFieldError(name, text) {
      $(`login-${name}-error`).textContent = text;
      $(`login-${name}`).setAttribute("aria-invalid", text ? "true" : "false");
    }

    function clearErrors() {
      setFieldError("username", "");
      setFieldError("password", "");
      formError.textContent = "";
    }

    function setBusy(busy) {
      submit.disabled = busy;
      renderBusy(submit, busy, "登录", "登录中…");
      user.readOnly = busy;
      pass.readOnly = busy;
    }

    function setPasswordVisible(visible) {
      const toggle = $("login-password-toggle");
      const label = visible ? "隐藏密码" : "显示密码";
      pass.type = visible ? "text" : "password";
      toggle.setAttribute("aria-pressed", String(visible));
      toggle.setAttribute("aria-label", label);
      toggle.title = label;
      $("login-password-icon").innerHTML = visible ? ICONS.eyeOff : ICONS.eye;
    }

    function reset() {
      clearErrors();
      setBusy(false);
      user.value = localStorage.getItem(LAST_USER_KEY) || "";
      pass.value = "";
      setPasswordVisible(false);
      (user.value ? pass : user).focus();
    }

    async function onSubmit(ev) {
      ev.preventDefault();
      if (submit.disabled) return;
      clearErrors();
      const username = user.value.trim();
      const password = pass.value;
      if (!username) {
        setFieldError("username", "请输入账号");
        return user.focus();
      }
      if (!password) {
        setFieldError("password", "请输入密码");
        return pass.focus();
      }

      setBusy(true);
      let res;
      try {
        res = await auth.login({ username, password });
      } catch {
        setBusy(false);
        formError.textContent = "无法连接后端服务. 请确认后端已启动后重试.";
        return;
      }
      setBusy(false);

      if (res.error) {
        formError.textContent = `${res.error.problem} ${res.error.next_step}`;
        pass.value = "";
        pass.focus();
        return;
      }
      localStorage.setItem(LAST_USER_KEY, username);
      if (res.session.mode === "watch") return openInUse(res);
      onLoggedIn(res, "ok", `已登录 ${res.session.account}.`);
    }

    // -- 账号已在另一处登录 --

    function renderPending() {
      const { session } = pending;
      const other = session.occupied_by;
      const offline = other?.online === false;
      $("in-use-account").textContent = session.account;
      $("in-use-state").textContent = session.account_free ? "的操作权已释放" : offline ? "的此前会话已离线" : "已在另一处登录";
      $("in-use-description").textContent = session.account_free
        ? "账号操作权已释放. 进入页面后, 可在顶部栏点击「在此处操作」获得操作权."
        : offline
          ? `此前会话已离线, 操作权仍在离线保留期内. 离线 ${formatDuration(session.grace_s)}后释放, 可只读进入并在顶部栏点击「在此处操作」.`
          : `本处只能只读观看, 不能修改设置或开始任务. 对方退出登录, 被服务端下线或离线 ${formatDuration(session.grace_s)}后, 可在顶部栏点「在此处操作」.`;
      $("in-use-watch").textContent = session.account_free ? "进入页面" : "只读进入";
      $("in-use-facts").hidden = !other;
      fillFacts($("in-use-facts"), other ? [
        ["登录时间", dayTime(other.created_at)],
        ["来源", placeLine(other)],
        ["状态", presenceNode(other)],
      ] : []);
      for (const id of ["in-use-watch", "in-use-switch", "in-use-close"]) $(id).disabled = Boolean(switching);
      renderBusy($("in-use-switch"), Boolean(switching), "换个账号", "退出中…");
    }

    function schedulePending(res) {
      pendingTimer = setTimeout(() => refreshPending(res), POLL_MS);
    }

    async function refreshPending(asked) {
      const check = ++pendingCheck;
      let res;
      try {
        res = await auth.inspect(asked);
      } catch {
        if (pending !== asked || switching || check !== pendingCheck) return;
        $("in-use-error").textContent = "无法更新账号占用状态. 请确认后端连接后重试.";
        schedulePending(asked);
        return;
      }
      // 弹窗已关闭或开始退出时, 旧检查结果不得恢复弹窗或覆盖新会话.
      if (pending !== asked || switching || check !== pendingCheck) return;
      if (res.error?.status === 401) {
        stopPending();
        pass.value = "";
        showNotice(LP.leaveReason(res.error.code));
        pass.focus();
        return;
      }
      if (res.error) {
        $("in-use-error").textContent = `${res.error.problem} ${res.error.next_step}`;
      } else {
        asked.session = res.session;
        $("in-use-error").textContent = exitError;
        renderPending();
      }
      schedulePending(asked);
    }

    function openInUse(res) {
      stopPending();
      pending = res;
      exitError = "";
      $("in-use-error").textContent = "";
      renderPending();
      inUse.showModal();
      $("in-use-watch").focus();
      schedulePending(res);
    }

    function enterReadOnly() {
      if (!pending || switching) return;
      const res = pending;
      const { session } = res;
      stopPending();
      const text = session.account_free || session.occupied_by?.online === false
        ? `${readOnlyReason(session)} 本处为只读观看.`
        : `账号 ${session.account} 已在另一处登录 (${session.occupied_by?.ip ?? "未知来源"}). 本处为只读观看.`;
      onLoggedIn(res, "warn", text);
    }

    // 换个账号, 右上角叉号, Esc, 点遮罩: 退出成功后回到表单, 失败留在弹窗内重试.
    async function switchAccount() {
      if (!pending || switching) return;
      const asked = pending;
      switching = asked;
      pendingCheck += 1;
      clearTimeout(pendingTimer);
      setBusy(true);
      pass.value = "";
      exitError = "";
      $("in-use-error").textContent = "";
      renderPending();
      try {
        await auth.discard(asked);
      } catch {
        if (pending !== asked) return;
        switching = null;
        setBusy(false);
        exitError = "退出此前登录失败. 请确认后端连接后重试「换个账号」.";
        $("in-use-error").textContent = exitError;
        renderPending();
        $("in-use-switch").focus();
        schedulePending(asked);
        return;
      }
      if (pending !== asked) return;
      stopPending();
      setBusy(false);
      user.focus();
      user.select();
    }

    // -- 绑定 --

    $("login-form").addEventListener("submit", onSubmit);
    for (const name of ["username", "password"]) {
      $(`login-${name}`).addEventListener("input", () => {
        setFieldError(name, "");
        formError.textContent = "";
      });
    }
    const capsHint = (ev) => {
      if (ev.getModifierState) $("login-caps").hidden = !ev.getModifierState("CapsLock");
    };
    pass.addEventListener("keydown", capsHint);
    pass.addEventListener("keyup", capsHint);
    pass.addEventListener("blur", () => { $("login-caps").hidden = true; });
    $("login-password-toggle").addEventListener("click", () => {
      setPasswordVisible(pass.type === "password");
      pass.focus();
    });

    $("in-use-watch").addEventListener("click", enterReadOnly);
    $("in-use-switch").addEventListener("click", switchAccount);
    $("in-use-close").addEventListener("click", switchAccount);
    inUse.addEventListener("cancel", (ev) => { ev.preventDefault(); switchAccount(); });
    inUse.addEventListener("click", (ev) => { if (isBackdropClick(ev, inUse)) switchAccount(); });

    setPasswordVisible(false);

    return {
      /** 显示登录页与原因提示; 从隐藏变为显示时重置表单. */
      show(reason) {
        showNotice(reason);
        if (!view.hidden) return;
        view.hidden = false;
        reset();
      },
      hide() {
        stopPending();
        view.hidden = true;
      },
      /** 忘记上次账号并重置表单 (演示面板重置数据时使用). */
      forget() {
        stopPending();
        localStorage.removeItem(LAST_USER_KEY);
        if (!view.hidden) reset();
      },
    };
  }

  LP.createLoginView = createLoginView;
})();
