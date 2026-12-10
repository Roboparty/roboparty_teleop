import { $, patch } from "./dom.js";
import { renderFloat } from "./preview.js";

// 只重绘窗口内容，保留遮罩和打开时的过渡。
export function createPreviewDialog(host, renderPage) {
  let opened = false;
  let returnFocus = null;

  function focusClose() {
    $('[data-k="pf-close"]', host)?.focus({ preventScroll: true });
  }

  function open(from) {
    returnFocus = from;
    opened = true;
    renderPage();
    focusClose();
  }

  function close() {
    if (!opened) return;
    opened = false;
    renderPage();
    const back = returnFocus?.isConnected ? returnFocus : $('[data-k="pv-float"]');
    returnFocus = null;
    back?.focus({ preventScroll: true });
  }

  function render(view) {
    document.documentElement.classList.toggle("is-pf-open", opened);
    if (!opened) {
      if (host.firstElementChild) host.replaceChildren();
      return;
    }
    const fresh = !host.firstElementChild;
    if (fresh) {
      host.innerHTML = `<div class="pf-backdrop pf--enter" data-act="ui" data-ui="float-close" data-self="1"><section class="pf" role="dialog" aria-modal="true" aria-labelledby="pf-title"></section></div>`;
    }
    patch($(".pf", host), renderFloat(view));
    if (fresh) {
      const backdrop = host.firstElementChild;
      void backdrop.offsetWidth;
      backdrop.classList.remove("pf--enter");
    }
  }

  return { open, close, focusClose, isOpen: () => opened, render };
}
