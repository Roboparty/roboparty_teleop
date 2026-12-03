// 移入立即展开. 移出留一点余量, 鼠标擦过边缘又移回时不闪烁.
const SIDE_NAV_CLOSE_DELAY = 80;

/**
 * 侧栏默认收起. 鼠标停在侧栏上或键盘焦点进入侧栏时展开, 离开后收起.
 * 展开的面板浮在内容区上方, 不改变页面布局.
 *
 * @param {HTMLElement} root
 * @param {object} options
 * @param {{id:string,label:string,href:string,icon?:string}[]} options.items
 * @param {string} options.current
 * @param {(id:string, ev:MouseEvent)=>void} [options.onNavigate] 接管页签跳转
 * @param {(collapsed:boolean)=>void} [options.onToggle] 展开或收起后调用
 */
function createSideNav(root, { items, current, onNavigate, onToggle }) {
  let currentId = current;
  let isCollapsed = true;
  let timer;

  const view = mountSideNavView(root, items, {
    onSelect: onNavigate && ((id, ev) => {
      if (id !== currentId) onNavigate(id, ev);
    }),
  });

  function setCurrent(id) {
    currentId = id;
    view.renderCurrent(id);
  }

  function setCollapsed(next) {
    clearTimeout(timer);
    if (next === isCollapsed) return;
    isCollapsed = next;
    view.renderCollapsed(next);
    onToggle?.(next);
  }

  function schedule(next, delay) {
    clearTimeout(timer);
    if (next !== isCollapsed) timer = setTimeout(() => setCollapsed(next), delay);
  }

  const hasKeyboardFocus = () => !!root.querySelector(":focus-visible");

  // 触屏没有悬停: 轻触直接跳转, 不展开.
  root.addEventListener("pointerenter", (ev) => {
    if (ev.pointerType !== "touch") setCollapsed(false);
  });
  root.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType !== "touch" && !hasKeyboardFocus()) schedule(true, SIDE_NAV_CLOSE_DELAY);
  });
  // 键盘用户 Tab 进入时立即展开, 离开侧栏时收起.
  root.addEventListener("focusin", (ev) => {
    if (ev.target.matches(":focus-visible")) setCollapsed(false);
  });
  root.addEventListener("focusout", (ev) => {
    if (!root.contains(ev.relatedTarget) && !root.matches(":hover")) setCollapsed(true);
  });
  root.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") setCollapsed(true);
  });

  setCurrent(current);
  watchExpandedWidth(root, items);
  view.renderCollapsed(true);
  return { setCurrent, isCollapsed: () => isCollapsed };
}
