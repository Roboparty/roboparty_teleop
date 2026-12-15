// 登录原型的常量与静态数据. 各模块以普通脚本加载 (直接打开 file:// 即可运行), 统一挂在 window.LoginPrototype 下.
(() => {
  const LP = (window.LoginPrototype ??= {});

  // 导航图标与 side-nav 原型一致. 数据, 设置, 眼睛图标取自 Lucide (ISC 许可), 采集为自绘.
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

  LP.config = {
    APP_NAME: "RoboParty 数采平台",
    LOGO_SRC: "../../../assets/logo/logo矢量_蓝色.svg",
    TOKEN_KEY: "rp-login-prototype-token",
    LAST_USER_KEY: "rp-login-prototype-last-user",
    EXPIRY_WARN_MS: 10 * 60 * 1000,
    POLL_MS: 1000,
    ICONS,
    PAGES: [
      { id: "capture", label: "采集", href: "#/capture", icon: ICONS.capture, desc: "准备 → 批次 → 单段采集流程 → 段验收" },
      { id: "data", label: "数据", href: "#/data", icon: ICONS.data, desc: "回传 → 质检 → 归档 → 清理" },
      { id: "settings", label: "设置", href: "#/settings", icon: ICONS.settings, desc: "默认值 / 连接 / 一键诊断" },
    ],
    // 回到登录页时的原因提示 (#/login?reason=...).
    LOGIN_NOTICES: {
      expired: { text: "登录已过期, 请重新登录.", warn: false },
      logout: { text: "已退出登录.", warn: false },
      kicked: { text: "当前登录已被服务端下线, 请重新登录.", warn: true },
      invalid: { text: "登录状态已失效, 请重新登录.", warn: false },
      unavailable: { text: "无法连接后端服务, 暂时无法恢复登录. 请确认后端已启动后刷新页面重试.", warn: true },
    },
  };
})();
