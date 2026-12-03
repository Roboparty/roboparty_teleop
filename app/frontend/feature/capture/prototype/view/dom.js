export const $ = (selector, root = document) => root.querySelector(selector);

const previousMarkup = new WeakMap();

// 只在内容变化时替换, 并恢复焦点与光标.
export function patch(el, html) {
  if (previousMarkup.get(el) === html) return false;
  previousMarkup.set(el, html);
  const active = document.activeElement;
  const key = active && el.contains(active) ? active.getAttribute("data-k") : null;
  const sel = key && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
  el.innerHTML = html;
  if (key) {
    const next = el.querySelector(`[data-k="${CSS.escape(key)}"]`);
    if (next && !next.disabled) {
      next.focus({ preventScroll: true });
      if (sel && "setSelectionRange" in next) try { next.setSelectionRange(sel[0], sel[1]); } catch (_) { /* number 输入不支持 */ }
    }
  }
  return true;
}

export function toast(text, tone) {
  const host = $("#cp-toasts");
  const el = document.createElement("div");
  el.className = `toast${tone === "warn" ? " toast--warn" : ""}`;
  el.textContent = text;
  host.append(el);
  setTimeout(() => el.remove(), 3600);
}
