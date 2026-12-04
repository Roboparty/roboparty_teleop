import { renderBatchbar } from "./batch-bar.js";
import { renderBeats } from "./beats.js";
import { renderChecklist } from "./checklist.js";
import { renderOverlay } from "./dialogs.js";
import { $, patch } from "./dom.js";
import { mountLog } from "./log.js";
import { renderPrecheck } from "./precheck.js";
import { renderPreview } from "./preview.js";
import { renderReview } from "./review.js";
import { renderBanners, renderStatusbar } from "./status.js";

export function createPageRenderer() {
  const banners = $("#cp-banners");
  const status = $("#cp-statusbar");
  const batchBar = $("#cp-batchbar");
  const main = $("#cp-main");
  const side = $("#cp-side");
  const overlay = $("#cp-overlay");
  const renderLog = mountLog($("#cp-log"));

  let last = null;
  // 进入 / 退出全屏时重绘, 让预览右上角在"展开"与"收起"之间切换 (与展开窗的收起按钮一致).
  document.addEventListener("fullscreenchange", () => last && renderPage(...last));

  function renderPage(view, ui, checklist) {
    last = [view, ui, checklist];
    patch(status, renderStatusbar(view));
    patch(banners, renderBanners(view));
    batchBar.classList.toggle("cp-batchbar--empty", !view.batch);
    patch(batchBar, renderBatchbar(view.batch, ui.nameDraft, ui.taskDraft));
    const hadChecklistFocus = checklist?.canContinue && main.contains(document.activeElement);
    if (patch(main, renderTask(view, ui, checklist)) && hadChecklistFocus && document.activeElement === document.body) {
      $("[data-k='cl-continue']", main)?.focus({ preventScroll: true });
    }
    const capturing = view.mode === "capturing" || view.mode === "saving";
    // 离开采集中时预览若仍全屏, 自动收起 (其余模式的放大方式是展开窗).
    if (!capturing && document.fullscreenElement?.contains(side)) document.exitFullscreen();
    patch(side, renderPreview(view, {
      verify: view.focusPreview,
      fullscreen: capturing,
      isFullscreen: capturing && !!document.fullscreenElement?.contains(side),
    }));
    renderLog(view, ui.logFilter);
    syncOverlay(overlay, renderOverlay(view, ui.dialog));
  }
  return renderPage;
}

function renderTask(view, ui, checklist) {
  if (checklist) return renderChecklist(view, checklist);
  if (view.mode === "review") return renderReview(view, ui.review);
  if (view.precheck) return renderPrecheck(view, ui.precheck);
  return renderBeats(view, ui.menu);
}

function syncOverlay(host, markup) {
  const hadModal = !!$(".modal-backdrop", host);
  if (patch(host, markup)) {
    const backdrop = $(".modal-backdrop", host);
    if (backdrop && !hadModal) {
      backdrop.classList.add("modal--enter");
      void backdrop.offsetWidth;
      backdrop.classList.remove("modal--enter");
    }
    const autofocus = $("[data-autofocus]:not([disabled])", host);
    if (autofocus && !host.contains(document.activeElement)) autofocus.focus();
  }
  document.documentElement.classList.toggle("is-modal-open", !!host.firstElementChild);
}
