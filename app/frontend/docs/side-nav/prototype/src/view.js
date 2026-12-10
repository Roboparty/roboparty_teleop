function createLink({ className, href, onNavigate }) {
  const link = document.createElement("a");
  link.className = className;
  link.href = href;
  if (onNavigate) {
    // 保留浏览器默认的修饰键点击行为, 例如在新标签页打开链接.
    link.addEventListener("click", (ev) => {
      if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      ev.preventDefault();
      onNavigate(ev);
    });
  }
  return link;
}

function createIcon(markup) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "side-nav__icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.innerHTML = markup;
  return svg;
}

function createBrand(root, { logoSrc, href, label, onNavigate }) {
  const link = createLink({ className: "brand__link", href, onNavigate });
  link.setAttribute("aria-label", "RoboParty, 返回" + label);
  const logo = document.createElement("img");
  logo.className = "brand__logo";
  logo.src = logoSrc;
  logo.alt = "";
  link.append(logo);
  root.classList.add("brand");
  root.replaceChildren(link);
}

function mountSideNavView(root, items, { onSelect }) {
  const nav = document.createElement("nav");
  nav.className = "side-nav__nav";
  nav.id = "side-nav-items";
  nav.setAttribute("aria-label", "主导航");

  const links = new Map();
  for (const { id, href, label, icon } of items) {
    const link = createLink({
      className: "side-nav__item",
      href,
      onNavigate: onSelect && ((ev) => onSelect(id, ev)),
    });
    link.dataset.page = id;
    link.title = label;
    if (icon) link.append(createIcon(icon));
    const text = document.createElement("span");
    text.className = "side-nav__label";
    text.textContent = label;
    link.append(text);
    links.set(id, link);
    nav.append(link);
  }

  root.classList.add("side-nav");
  root.replaceChildren(nav);

  return {
    renderCurrent(id) {
      for (const [pageId, link] of links) {
        if (pageId === id) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      }
    },
    renderCollapsed(collapsed) {
      root.dataset.collapsed = String(collapsed);
    },
  };
}
