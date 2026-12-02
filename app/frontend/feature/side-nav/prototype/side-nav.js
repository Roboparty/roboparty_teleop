// 侧边导航栏组件: 无依赖, 普通脚本, 提供全局函数 createSideNav 与 createBrand, 可直接以 file:// 打开.
// 只负责渲染导航, 不持有业务状态, 不显示任何状态. 页面清单和当前页由调用方传入.
// 标识 (createBrand) 在页面顶部栏左侧, 与侧栏分开挂载; 侧栏在顶部栏下方, 最上面是展开 / 收起按钮 (在导航容器 #side-nav-items 内).

/** 导航图标: 24×24 画布, 描边色跟随文字 (currentColor), 仅作装饰. */
function createIcon(markup) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "side-nav__icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.innerHTML = markup;
  return svg;
}

/** 链接点击交给调用方接管 (单页路由). 保留新标签页, 复制链接等浏览器默认操作. */
function bindNavigate(a, handler) {
  if (!handler) return;
  a.addEventListener("click", (ev) => {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    handler(ev);
  });
}

// 展开, 收起按钮的图标: 最简单的箭头. 收起时 ">" (点击展开), 展开时 "<" (点击收起). Lucide chevron-right / chevron-left.
const TOGGLE_ICON_OPEN = '<path d="m9 18 6-6-6-6"/>';
const TOGGLE_ICON_CLOSE = '<path d="m15 18-6-6 6-6"/>';

/**
 * 品牌标识链接, 挂在页面顶部栏左侧. 点击回到首页 (采集).
 * @param {HTMLElement} root  挂载点
 * @param {object} options
 * @param {string} options.logoSrc  蓝色版标识的 URL
 * @param {string} options.href     首页链接
 * @param {string} options.label    首页名称, 用于无障碍文案 "RoboParty, 返回{label}"
 * @param {(ev:MouseEvent)=>void} [options.onNavigate]  提供时拦截默认跳转
 */
function createBrand(root, { logoSrc, href, label, onNavigate }) {
  root.classList.add("brand");
  root.replaceChildren();
  const a = document.createElement("a");
  a.className = "brand__link";
  a.href = href;
  a.setAttribute("aria-label", "RoboParty, 返回" + label);
  const logo = document.createElement("img");
  logo.className = "brand__logo";
  logo.src = logoSrc;
  logo.alt = "";
  a.append(logo);
  bindNavigate(a, onNavigate);
  root.append(a);
}

/**
 * 侧边导航栏. 展开宽度按最长的导航名称自动计算, 限制在 CSS 变量 --rp-side-nav-min-width 与 --rp-side-nav-max-width 之间, 过长的名称显示省略号.
 * @param {HTMLElement} root   挂载点, 一般是 <aside>
 * @param {object} options
 * @param {{id:string,label:string,href:string,icon?:string}[]} options.items
 *        icon 为 24×24 线性图标的 SVG 内部标记 (path 等), 由组件统一设置描边与尺寸.
 * @param {string} options.current  当前页 id
 * @param {boolean} [options.collapsed=true]  初始是否为收起状态, 默认收起 (只显示图标)
 * @param {(id:string, ev:MouseEvent)=>void} [options.onNavigate]
 *        提供时拦截链接的默认跳转, 用于单页应用路由; 不提供则按 href 正常跳转.
 * @param {(collapsed:boolean)=>void} [options.onToggle]
 *        展开或收起后调用, 页面外壳据此显示或隐藏内容区顶部的功能区域名.
 */
function createSideNav(root, { items, current, collapsed = true, onNavigate, onToggle }) {
  root.classList.add("side-nav");
  root.replaceChildren();

  let currentId = current;
  let isCollapsed = collapsed;

  // 展开 / 收起按钮: 在 #side-nav-items 里面, 是侧栏最上面的一行, 其下才是导航项. 收起时在行左, 展开时在行右 (见 CSS).
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "side-nav__toggle";
  const toggleIcon = createIcon("");
  toggle.append(toggleIcon);
  toggle.addEventListener("click", () => setCollapsed(!isCollapsed));

  const nav = document.createElement("nav");
  nav.className = "side-nav__nav";
  nav.id = "side-nav-items";
  nav.setAttribute("aria-label", "主导航");
  nav.append(toggle);

  const links = new Map();

  for (const item of items) {
    const a = document.createElement("a");
    a.className = "side-nav__item";
    a.href = item.href;
    a.dataset.page = item.id;
    // 收起时文字隐藏, 名称靠悬停提示; 展开时名称过长被省略号截断, 悬停提示也能看到全称.
    a.title = item.label;
    if (item.icon) a.append(createIcon(item.icon));
    const text = document.createElement("span");
    text.className = "side-nav__label";
    text.textContent = item.label;
    a.append(text);

    // 点击当前页不重复跳转.
    bindNavigate(a, onNavigate && ((ev) => { if (item.id !== currentId) onNavigate(item.id, ev); }));
    links.set(item.id, a);
    nav.append(a);
  }

  root.append(nav);

  function setCurrent(id) {
    currentId = id;
    for (const [pid, a] of links) {
      if (pid === id) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
  }

  // 展开宽度 = 侧栏内边距 + 导航项内边距 + 图标 + 间距 + 最长名称, 限制在 [最小, 最大] 之间.
  // 用一个不可见的探针按真实字体量取名称宽度, 字体加载完成或窗口变化后重算.
  function fitWidth() {
    const css = getComputedStyle(root);
    const px = (name, fallback) => parseFloat(css.getPropertyValue(name)) || fallback;
    const probe = document.createElement("span");
    probe.className = "side-nav__probe";
    let widest = 0;
    root.append(probe);
    for (const item of items) {
      probe.textContent = item.label;
      widest = Math.max(widest, probe.getBoundingClientRect().width);
    }
    probe.remove();
    const chrome = 12 * 2 + 10 + (items.some((i) => i.icon) ? 20 + 12 : 0) + 14; // 侧栏内边距, 项左内边距, 图标与间距, 项右内边距
    const width = Math.min(px("--rp-side-nav-max-width", 240), Math.max(px("--rp-side-nav-min-width", 120), Math.ceil(widest + chrome)));
    root.style.setProperty("--rp-side-nav-width", width + "px");
  }

  function setCollapsed(next) {
    isCollapsed = next;
    root.dataset.collapsed = String(next);
    toggle.setAttribute("aria-expanded", String(!next));
    const name = next ? "展开导航栏" : "收起导航栏";
    toggle.setAttribute("aria-label", name);
    toggle.title = name;
    toggleIcon.innerHTML = next ? TOGGLE_ICON_OPEN : TOGGLE_ICON_CLOSE;
    onToggle?.(next);
  }

  setCurrent(current);
  fitWidth();
  document.fonts?.ready.then(fitWidth);
  addEventListener("resize", fitWidth);
  setCollapsed(isCollapsed);
  return { setCurrent, setCollapsed, isCollapsed: () => isCollapsed };
}
