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

  const app = $(".app");
  let last = null;
  let overlayOpener = null; // 打开当前弹窗 / 标定引导 / 向导的控件, 关闭后焦点回到这里
  // 进入 / 退出全屏时重绘, 让预览右上角在"展开"与"收起"之间切换 (与展开窗的收起按钮一致).
  document.addEventListener("fullscreenchange", () => last && renderPage(...last));

  function renderPage(view, ui, checklist, { previewOpen = false } = {}) {
    last = [view, ui, checklist, { previewOpen }];
    const opener = describeFocus(document.activeElement); // 重绘前记下焦点, 菜单项会在重绘中消失
    patch(status, renderStatusbar(view));
    patch(banners, renderBanners(view));
    batchBar.classList.toggle("cp-batchbar--empty", !view.batch);
    patch(batchBar, renderBatchbar(view.batch, ui.nameDraft, ui.taskDraft, view.mode === "review" && view.review ? view.review.sessionId : ""));
    const hadMainFocus = main.contains(document.activeElement);
    if (patch(main, renderTask(view, ui, checklist)) && hadMainFocus && !main.contains(document.activeElement)) {
      // 获得焦点的控件在重绘中消失 (清单项自动收起, 菜单项执行后菜单收起等): 焦点留在任务卡内, 不丢到页面开头.
      focusFirst([opener?.key && `[data-k="${CSS.escape(opener.key)}"]`, checklist?.canContinue && "[data-k='cl-continue']", ".cl-item.is-open > .cl-head", ".panel__foot button:not([disabled])"], main);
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
    syncOverlay(overlay, renderOverlay(view, ui.dialog), opener, previewOpen);
  }

  // 弹窗 (确认, 复查, 换穿戴者), 标定引导, 结束批次向导共用: 打开时背景 inert, 焦点进入窗内;
  // 关闭时 (无论按钮, 遮罩, Esc 还是后端推送关闭) 焦点回到打开它的控件, 控件已不在时回到任务卡.
  function syncOverlay(host, markup, opener, previewOpen) {
    const wasOpen = !!host.firstElementChild;
    const hadModal = !!$(".modal-backdrop", host);
    const changed = patch(host, markup);
    const isOpen = !!host.firstElementChild;
    app.inert = isOpen || previewOpen;
    document.documentElement.classList.toggle("is-modal-open", isOpen);
    if (!wasOpen && isOpen) overlayOpener = opener;
    if (changed && isOpen) {
      const backdrop = $(".modal-backdrop", host);
      if (backdrop && !hadModal) {
        backdrop.classList.add("modal--enter");
        void backdrop.offsetWidth;
        backdrop.classList.remove("modal--enter");
      }
      if (!host.contains(document.activeElement)) {
        focusFirst(["[data-autofocus]:not([disabled])", "button:not([disabled]), input:not([disabled]), select:not([disabled])"], host);
      }
    }
    if (wasOpen && !isOpen) {
      const back = overlayOpener;
      overlayOpener = null;
      if (back?.el?.isConnected && !back.el.disabled) back.el.focus({ preventScroll: true });
      else focusFirst([back?.key && `[data-k="${CSS.escape(back.key)}"]:not([disabled])`, "#cp-main .panel__foot button:not([disabled])", "#cp-main .card"], document);
    }
  }
  return renderPage;
}

// 焦点所在控件的描述: 菜单内的项记为菜单的触发按钮 (菜单项执行后会随菜单收起).
function describeFocus(el) {
  if (!el || el === document.body) return null;
  const trigger = el.closest(".menu__pop")?.closest(".menu")?.querySelector("[aria-haspopup]");
  const target = trigger || el;
  return { el: target, key: target.getAttribute("data-k") };
}

// 依次尝试候选, 跳过不可聚焦的 (如处理中被禁用的按钮), 直到焦点真正落下.
function focusFirst(selectors, root) {
  for (const sel of selectors) {
    if (!sel) continue;
    const el = root.querySelector(sel);
    if (!el || el.disabled) continue;
    if (!el.matches("button, input, select, textarea, [href], [tabindex]")) el.setAttribute("tabindex", "-1");
    el.focus({ preventScroll: true });
    if (document.activeElement === el) return el;
  }
  return null;
}

function renderTask(view, ui, checklist) {
  if (checklist) return renderChecklist(view, checklist);
  if (view.mode === "review") return renderReview(view, ui.review, ui.menu);
  if (view.precheck) return renderPrecheck(view, ui.precheck);
  return renderBeats(view, ui.menu);
}
