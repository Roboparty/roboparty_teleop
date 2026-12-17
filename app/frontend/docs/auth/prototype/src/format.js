// 文案格式化: 纯函数, 不访问 DOM 与状态.
(() => {
  const LP = (window.LoginPrototype ??= {});

  const pad = (n) => String(n).padStart(2, "0");
  const hm = (t) => `${pad(new Date(t).getHours())}:${pad(new Date(t).getMinutes())}`;
  const hms = (t) => `${hm(t)}:${pad(new Date(t).getSeconds())}`;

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

  const placeLine = (p) => `${p.ip} · ${p.agent}`;

  function readOnlyReason(session) {
    if (session.account_free) return `账号 ${session.account} 的操作权已释放. 可点「在此处操作」开始操作.`;
    if (session.occupied_by?.online === false) return `账号 ${session.account} 的此前会话已离线, 操作权仍在离线保留期内.`;
    return `只读观看: 账号 ${session.account} 已在另一处操作.`;
  }

  function describeAgent(ua) {
    const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "浏览器";
    const os = /Windows/.test(ua) ? "Windows" : /Mac OS/.test(ua) ? "macOS" : /Android/.test(ua) ? "Android" : /Linux/.test(ua) ? "Linux" : "未知系统";
    return `${browser} · ${os}`;
  }

  LP.format = { hm, hms, dayTime, formatDuration, placeLine, describeAgent, readOnlyReason };
})();
