// 登录页: 原因提示, 登录表单 (校验, 处理中, 密码显示切换, 大写锁定提示) 与 "账号已在另一处登录" 弹窗.
// 登录成功后调用 onLoggedIn(res, level, text), 由外部采用会话并跳转.
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { ICONS, LAST_USER_KEY, LOGIN_NOTICES } = LP.config;
  const { dayTime, formatDuration, placeLine } = LP.format;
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

    function openInUse(res) {
      const { session } = res;
      const other = session.occupied_by;
      pending = res;
      $("in-use-account").textContent = session.account;
      $("in-use-grace").textContent = formatDuration(session.grace_s);
      fillFacts($("in-use-facts"), [
        ["登录时间", dayTime(other.created_at)],
        ["来源", placeLine(other)],
        ["状态", presenceNode(other)],
      ]);
      inUse.showModal();
      $("in-use-watch").focus();
    }

    function enterReadOnly() {
      const res = pending;
      pending = null;
      inUse.close();
      onLoggedIn(res, "warn", `账号 ${res.session.account} 已在另一处登录 (${res.session.occupied_by.ip}). 本处为只读观看.`);
    }

    // 换个账号, 右上角叉号, Esc, 点遮罩: 丢弃刚建立的只读会话, 回到表单.
    function switchAccount() {
      const res = pending;
      pending = null;
      if (inUse.open) inUse.close();
      if (res) auth.discard(res);
      pass.value = "";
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
        const notice = LOGIN_NOTICES[reason];
        const el = $("login-notice");
        el.hidden = !notice;
        el.textContent = notice ? notice.text : "";
        el.classList.toggle("login__notice--warn", Boolean(notice?.warn));
        if (!view.hidden) return;
        view.hidden = false;
        reset();
      },
      hide() {
        view.hidden = true;
      },
      /** 忘记上次账号并重置表单 (演示面板重置数据时使用). */
      forget() {
        localStorage.removeItem(LAST_USER_KEY);
        if (!view.hidden) reset();
      },
    };
  }

  LP.createLoginView = createLoginView;
})();
