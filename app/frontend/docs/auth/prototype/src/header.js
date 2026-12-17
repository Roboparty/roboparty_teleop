// 顶部栏账号区: 连接中断与只读观看状态, 「在此处操作」, 账号按钮与菜单, 退出登录确认.
(() => {
  const LP = (window.LoginPrototype ??= {});
  const { dayTime, formatDuration, hm, readOnlyReason } = LP.format;
  const { $, fillFacts, statusNode, renderBusy, isBackdropClick } = LP.dom;

  function createHeader({ auth }) {
    const occupyBtn = $("occupy-btn");
    const accountBtn = $("account-btn");
    const menu = $("account-menu");
    const logoutDlg = $("logout-dialog");

    function render() {
      const s = auth.session;
      if (!s) return;
      const watch = s.mode === "watch";

      // 状态
      $("conn-pill").hidden = auth.connected;
      $("watch-pill").hidden = !watch;
      $("watch-detail").textContent = s.account_free
        ? " (操作权已释放)"
        : s.occupied_by?.online === false ? " (此前会话已离线)" : " (本账号已在另一处登录)";
      occupyBtn.disabled = !s.account_free || auth.occupying;
      renderBusy(occupyBtn, auth.occupying, "在此处操作", "处理中…");
      occupyBtn.title =
        watch && !s.account_free && s.occupied_by
          ? s.occupied_by.online === false
            ? `${readOnlyReason(s)} 离线 ${formatDuration(s.grace_s)}后可在此处操作.`
            : `账号 ${s.account} 正在另一处操作 (登录于 ${hm(s.occupied_by.created_at)}, ${s.occupied_by.ip}). 对方退出, 被服务端下线或离线 ${formatDuration(s.grace_s)}后可在此处操作.`
          : `在此处获得账号 ${s.account} 的操作权`;

      // 账号按钮与菜单
      const initial = s.account.slice(0, 1).toUpperCase();
      $("account-avatar").textContent = initial;
      $("account-avatar").hidden = auth.loggingOut;
      $("account-busy").hidden = !auth.loggingOut;
      accountBtn.disabled = auth.loggingOut;
      accountBtn.setAttribute("aria-busy", String(auth.loggingOut));
      $("account-logout").disabled = auth.loggingOut;
      $("account-menu-avatar").textContent = initial;
      $("account-name").textContent = auth.loggingOut ? "退出中…" : s.account;
      accountBtn.title = auth.loggingOut ? "正在退出登录…" : `${s.account} · ${s.display_name}`;
      accountBtn.setAttribute("aria-label", auth.loggingOut ? "正在退出登录…" : `${s.account} · ${s.display_name}`);
      $("account-menu-name").textContent = s.account;
      $("account-menu-display").textContent = s.display_name;
      fillFacts($("account-facts"), [
        ["本处状态", statusNode("tag", watch ? "warn" : "ok", watch ? "只读观看" : "操作中")],
        ["登录时间", dayTime(s.created_at)],
        ["到期时间", dayTime(s.expires_at)],
      ]);
    }

    // -- 账号菜单 --

    function openMenu() {
      menu.hidden = false;
      accountBtn.setAttribute("aria-expanded", "true");
      $("account-logout").focus();
    }

    function closeMenu({ restoreFocus = false } = {}) {
      if (menu.hidden) return;
      menu.hidden = true;
      accountBtn.setAttribute("aria-expanded", "false");
      if (restoreFocus) accountBtn.focus();
    }

    // -- 退出登录: 本处正在操作时先确认, 只读观看直接退出 --

    function onLogoutClick() {
      if (auth.loggingOut) return;
      closeMenu();
      if (auth.session?.mode !== "active") return auth.logout();
      logoutDlg.showModal();
      // 遵循 capture/design.md §7.4: 确认类弹窗初始焦点在右上角关闭叉号, 防按 Enter 误触发.
      $("logout-close").focus();
    }

    function cancelLogout() {
      if (logoutDlg.open) logoutDlg.close();
      accountBtn.focus();
    }

    occupyBtn.addEventListener("click", () => auth.occupy());

    accountBtn.addEventListener("click", () => (menu.hidden ? openMenu() : closeMenu()));
    $("account-logout").addEventListener("click", onLogoutClick);
    document.addEventListener("click", (ev) => {
      if (!$("account").contains(ev.target)) closeMenu();
    });
    $("account").addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") closeMenu({ restoreFocus: true });
    });

    $("logout-confirm").addEventListener("click", () => {
      logoutDlg.close();
      auth.logout();
    });
    $("logout-close").addEventListener("click", cancelLogout);
    logoutDlg.addEventListener("cancel", (ev) => { ev.preventDefault(); cancelLogout(); });
    logoutDlg.addEventListener("click", (ev) => { if (isBackdropClick(ev, logoutDlg)) cancelLogout(); });

    return { render, closeMenu };
  }

  LP.createHeader = createHeader;
})();
