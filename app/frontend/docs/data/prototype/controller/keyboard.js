// 键盘 (设计 §7.2): Esc 逐层关闭, 弹窗 / 详情抽屉焦点陷阱, 菜单与标签方向键, "/" 聚焦搜索, 列表 ↑/↓ 与 Enter.
import { $, $$ } from "../view/dom.js";
import { FOCUSABLE, isTyping } from "./browser.js";

export function createKeyboard({ ui, el, render, getView, closeMenu, drawer, dialogs }) {
  function trapTab(ev, root) {
    const items = $$(FOCUSABLE, root).filter((e) => e.getClientRects().length);
    ev.preventDefault();
    if (!items.length) return;
    const i = items.indexOf(document.activeElement);
    const next = i === -1 ? (ev.shiftKey ? items.length - 1 : 0) : (i + (ev.shiftKey ? -1 : 1) + items.length) % items.length;
    items[next].focus();
  }

  /** 在可见行间移动键盘高亮, 已打开的抽屉跟随切换. */
  function moveRow(step) {
    const ids = (getView()?.rows || []).map((r) => r.session_id);
    if (!ids.length) return;
    const i = Math.max(0, ids.indexOf(ui.focusId));
    const next = ids[Math.min(ids.length - 1, Math.max(0, i + step))];
    ui.focusId = next;
    drawer.follow(next);
    render();
    const row = $(`[data-k="row-${CSS.escape(next)}"]`);
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: "nearest" });
    drawer.scrollTop();
  }

  /** 菜单项: ↑/↓ 循环, Home / End 首尾. */
  function moveMenu(ev, pop) {
    ev.preventDefault();
    const items = $$("[role^='menuitem']", pop);
    const i = items.indexOf(ev.target);
    const k = ev.key;
    const next = k === "Home" ? 0 : k === "End" ? items.length - 1 : (i + (k === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[next]?.focus();
  }

  /** 标签页与位置分段控件: ←/→ 切换并保持焦点. */
  function moveSegment(ev, t, role) {
    ev.preventDefault();
    const group = $$(role === "tab" ? ".dp-tab" : ".ios-seg__opt", t.parentElement);
    const next = group[(group.indexOf(t) + (ev.key === "ArrowRight" ? 1 : -1) + group.length) % group.length];
    next.click();
    $(`[data-k="${CSS.escape(next.dataset.k)}"]`)?.focus();
  }

  function onKey(ev) {
    const t = ev.target;
    if (ev.key === "Escape") {
      // 优先级: 模态对话框 → 弹层菜单 → 详情抽屉.
      if (ui.dialog) { ev.preventDefault(); return dialogs.close(); }
      if (ui.menu) { ev.preventDefault(); return closeMenu({ restore: true }); }
      if (ui.drawer && ui.route.name === "list") { ev.preventDefault(); return drawer.close(); }
      return null;
    }
    if (ev.key === "Tab") {
      if (ui.dialog) return trapTab(ev, $("#dp-overlay .modal"));
      if (ui.menu) closeMenu({ restore: true });
      if (el.drawer.hasAttribute("aria-modal")) return trapTab(ev, el.drawer);
      return null;
    }
    const pop = t.closest?.(".menu__pop");
    if (pop && ["ArrowDown", "ArrowUp", "Home", "End"].includes(ev.key)) return moveMenu(ev, pop);
    if (ui.dialog) return null;
    if (ev.key === "/" && !isTyping(t) && ui.route.name === "list") {
      ev.preventDefault();
      if (!el.main.inert) $('[data-k="tb-search"]')?.focus();
      return null;
    }
    const role = t.getAttribute?.("role");
    if ((role === "tab" || (role === "radio" && t.closest(".dp-loc"))) && ["ArrowLeft", "ArrowRight"].includes(ev.key)) return moveSegment(ev, t, role);
    if (t.classList?.contains("dp-row") && !t.classList.contains("dp-row--derived")) {
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); return moveRow(ev.key === "ArrowDown" ? 1 : -1); }
      if (ev.key === "Enter") {
        ev.preventDefault();
        if (ui.drawer?.id === t.dataset.id) return $('[data-k="dr-close"]', el.drawer)?.focus();
        return drawer.open(t.dataset.id);
      }
    }
    return null;
  }

  return { onKey };
}
