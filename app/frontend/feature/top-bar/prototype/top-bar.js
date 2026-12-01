// 顶部栏组件: 无依赖, 普通脚本, 提供全局函数 createTopBar, 可直接以 file:// 打开. 只负责渲染导航与徽标, 不持有业务状态.
// 页面清单, 当前页和徽标数量都由调用方传入, 跟随后端推送更新.

/** 待办数量取整; 非数字或小于 1 时视为 0 (隐藏徽标). */
function normalizeCount(count) {
  return Number.isFinite(count) && count >= 1 ? Math.floor(count) : 0;
}

/** 徽标显示文字: 0 隐藏, 超过 99 显示 "99+". */
function formatBadge(count) {
  const n = normalizeCount(count);
  if (n === 0) return "";
  return n > 99 ? "99+" : String(n);
}

/**
 * @param {HTMLElement} root   挂载点, 一般是 <header>
 * @param {object} options
 * @param {string} options.logoSrc  蓝色版标识的 URL
 * @param {{id:string,label:string,href:string,badgeLabel?:string}[]} options.items
 * @param {string} options.current  当前页 id
 * @param {(id:string, ev:MouseEvent)=>void} [options.onNavigate]
 *        提供时拦截链接的默认跳转, 用于单页应用路由; 不提供则按 href 正常跳转.
 */
function createTopBar(root, { logoSrc, items, current, onNavigate }) {
  root.classList.add("top-bar");
  root.replaceChildren();

  let currentId = current;

  // 点击链接时, 提供了 onNavigate 就由调用方接管跳转. 标识与导航项走同一条路径, 行为一致.
  const bindNavigate = (a, id) => {
    if (!onNavigate) return;
    a.addEventListener("click", (ev) => {
      // 保留新标签页, 复制链接等浏览器默认操作.
      if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      ev.preventDefault();
      if (id !== currentId) onNavigate(id, ev);
    });
  };

  const brand = document.createElement("a");
  brand.className = "top-bar__brand";
  brand.href = items[0].href;
  brand.setAttribute("aria-label", "RoboParty, 返回" + items[0].label);
  const logo = document.createElement("img");
  logo.className = "top-bar__logo";
  logo.src = logoSrc;
  logo.alt = "";
  brand.append(logo);
  bindNavigate(brand, items[0].id);

  const nav = document.createElement("nav");
  nav.className = "top-bar__nav";
  nav.setAttribute("aria-label", "主导航");

  const links = new Map();
  const badges = new Map();
  const badgeLabels = new Map();

  for (const item of items) {
    const a = document.createElement("a");
    a.className = "top-bar__item";
    a.href = item.href;
    a.dataset.page = item.id;
    const text = document.createElement("span");
    text.textContent = item.label;
    a.append(text);

    if (item.badgeLabel) {
      const badge = document.createElement("span");
      badge.className = "top-bar__badge";
      badge.hidden = true;
      a.append(badge);
      badges.set(item.id, badge);
      badgeLabels.set(item.id, item.badgeLabel);
    }
    bindNavigate(a, item.id);
    links.set(item.id, a);
    nav.append(a);
  }

  // 全局状态栏的挂载位置, 由 status-bar 原型接入.
  const status = document.createElement("div");
  status.className = "top-bar__status";
  status.dataset.slot = "global-status";

  root.append(brand, nav, status);

  function setCurrent(id) {
    currentId = id;
    for (const [pid, a] of links) {
      if (pid === id) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
  }

  function setBadge(id, count) {
    const badge = badges.get(id);
    if (!badge) return;
    const n = normalizeCount(count);
    const text = formatBadge(n);
    const a = links.get(id);
    const label = items.find((i) => i.id === id).label;
    badge.hidden = text === "";
    badge.textContent = text;
    if (text) {
      a.setAttribute("aria-label", `${label}, ${badgeLabels.get(id)} ${n} 项`);
      a.title = `${badgeLabels.get(id)} ${n} 项`;
    } else {
      a.removeAttribute("aria-label");
      a.removeAttribute("title");
    }
  }

  setCurrent(current);
  return { setCurrent, setBadge, statusSlot: status };
}
