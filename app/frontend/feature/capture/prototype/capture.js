import { bindCaptureEvents } from "./controller/events.js";
import { checklistNext, checklistSelection, createUiState, resetTransientState, syncUiState } from "./controller/state.js";
import { $ } from "./view/dom.js";
import { createLiveUpdater, LIVE_INTERVAL } from "./view/live.js";
import { createPageRenderer } from "./view/page.js";
import { createPreviewDialog } from "./view/preview-dialog.js";

export function mountCapture(backend) {
  const ui = createUiState();
  const renderPage = createPageRenderer();
  const preview = createPreviewDialog($("#cp-float"), render);
  const updateLive = createLiveUpdater(backend);
  let view;

  function render() {
    view = backend.view();
    syncUiState(ui, view); // 自动创建批次已写入"最近操作", 不再弹提示
    // 全部通过后: 绑定任务的批次在清单底部"进入批次前检查"; 体验批次为"开始体验", 开始后直接进入单段采集流程.
    const next = checklistNext(view);
    const showChecklist = view.mode === "not_ready" || next === "trial" || (next === "precheck" && !ui.precheckEntered);
    const checklist = showChecklist ? { ...checklistSelection(ui, view), canContinue: !!next, next, busy: !!view.batchApplying } : null;
    renderPage(view, ui, checklist, { previewOpen: preview.isOpen() });
    preview.render(view);
    updateLive();
  }

  bindCaptureEvents({ backend, ui, getView: () => view, render, preview });
  backend.subscribe(render);
  render();
  setInterval(render, LIVE_INTERVAL);

  return { resetTransientState: () => resetTransientState(ui) };
}
