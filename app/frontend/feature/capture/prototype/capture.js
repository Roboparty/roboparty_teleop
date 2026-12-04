import { bindCaptureEvents } from "./controller/events.js";
import { canEnterPrecheck, checklistSelection, createUiState, resetTransientState, syncUiState } from "./controller/state.js";
import { $, toast } from "./view/dom.js";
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
    if (syncUiState(ui, view)) toast(`已就绪. 已自动创建批次 ${view.batch.name}`);
    const canContinue = canEnterPrecheck(view);
    const showChecklist = view.mode === "not_ready" || (canContinue && !ui.precheckEntered);
    const checklist = showChecklist ? { ...checklistSelection(ui, view), canContinue } : null;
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
