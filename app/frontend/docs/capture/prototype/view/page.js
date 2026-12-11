import { renderBatchbar } from "./batch-bar.js";
import { renderBeats } from "./beats.js";
import { renderChecklist } from "./checklist.js";
import { renderOverlay } from "./dialogs.js";
import { $, patch } from "./dom.js";
import { mountLog } from "./log.js";
import { renderPrecheck } from "./precheck.js";
import { renderPreview } from "./preview.js";
import { renderReview } from "./review.js";
import { renderStatusbar } from "./status.js";

function renderShellStatus(shell) {
  if (!shell) return "";
  const parts = [];
  if (shell.connection !== "connected") {
    parts.push(`<span class="operator-pill" role="status">${shell.connection === "connecting" ? "正在连接后端…" : "后端连接中断, 正在重连…"}</span>`);
  }
  if (shell.readOnly) {
    parts.push(`<span class="operator-pill" role="status">只读观看 (另一窗口持有操作权)<button type="button" class="operator-btn" data-act="cmd" data-cmd="claim_control" data-k="shell-claim">接管操作</button></span>`);
  }
  if (shell.mockMode) {
    parts.push(`<span class="mock-badge" title="当前以模拟适配器运行, 不连接实机机器人">模拟模式</span>`);
  }
  return parts.join("");
}

export function createPageRenderer() {
  const shellStatus = $("#app-header-status");
  const status = $("#cp-statusbar");
  const batchBar = $("#cp-batchbar");
  const main = $("#cp-main");
  const side = $("#cp-side");
  const overlay = $("#cp-overlay");
  const renderLog = mountLog($("#cp-log"));

  const app = $(".app");
  let last = null;
  let overlayOpener = null; // 打开当前弹窗 / 标定引导 / 向导的控件, 关闭后焦点回到这里
  let confirmReturn = null;
  // 进入 / 退出全屏时重绘, 让预览右上角在"展开"与"收起"之间切换 (与展开窗的收起按钮一致).
  document.addEventListener("fullscreenchange", () => last && renderPage(...last));

  function renderPage(view, ui, checklist, { previewOpen = false } = {}) {
    last = [view, ui, checklist, { previewOpen }];
    const opener = describeFocus(document.activeElement); // 重绘前记下焦点, 菜单项会在重绘中消失
    if (shellStatus) patch(shellStatus, renderShellStatus(view.shell));
    patch(status, renderStatusbar(view));
    batchBar.classList.toggle("cp-batchbar--empty", !view.batch);
    patch(batchBar, renderBatchbar(view.batch, ui.nameDraft, view.mode === "review" && view.review ? view.review.sessionId : "", ui.menu));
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
    const previousModal = $(".modal", host);
    const wasConfirm = previousModal?.getAttribute("role") === "alertdialog";
    const previousScroll = previousModal?.scrollTop;
    const openerInModal = previousModal?.contains(opener?.el);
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
      const modal = $(".modal", host);
      const isConfirm = modal?.getAttribute("role") === "alertdialog";
      if (!wasConfirm && isConfirm && openerInModal) {
        confirmReturn = { key: opener.key, scrollTop: previousScroll };
      }
      if (!host.contains(document.activeElement)) {
        // 二次确认替换整个向导. 返回时先恢复向导滚动位置, 再确保触发按钮可见.
        const back = wasConfirm && !isConfirm ? confirmReturn : null;
        if (back && modal) modal.scrollTop = back.scrollTop;
        const focused = focusFirst([back?.key && `[data-k="${CSS.escape(back.key)}"]`, "[data-autofocus]:not([disabled])", "button:not([disabled]), input:not([disabled]), select:not([disabled])"], host);
        focused?.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
      if (!isConfirm) confirmReturn = null;
    }
    if (wasOpen && !isOpen) {
      const back = overlayOpener;
      overlayOpener = null;
      confirmReturn = null;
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
  if (view.precheck) return renderPrecheck(view, ui.precheck, ui.menu);
  return renderBeats(view, ui.menu);
}
