// 局部界面状态独立于后端的就绪状态。
export function createUiState() {
  return {
    checklist: null,
    menu: null,
    logFilter: "all",
    review: { key: null, completion: null, wearer: null, tags: [], note: "" },
    precheck: { key: null, task: "", target: "", instruction: "", scene: "", hands: "both", maxSec: "", note: "", errors: {} },
    precheckEntered: false,
    nameDraft: null,
    taskDraft: null,
    dialog: null,
    lastMode: null,
    lastBatchState: null,
  };
}

export function resetTransientState(ui) {
  // 载入场景时跳过自动创建批次的提示。precheck.key 置空, 让批次前检查按新场景重新带出 (同名批次也不保留旧草稿和错误).
  Object.assign(ui, { dialog: null, menu: null, nameDraft: null, taskDraft: null, checklist: null, precheckEntered: false, lastMode: null, lastBatchState: null });
  ui.precheck = { ...ui.precheck, key: null, errors: {} };
}

export function syncUiState(ui, view) {
  const batchState = view.batch?.state ?? null;
  const createdBatch = batchState === "draft" && ui.lastBatchState === null && ui.lastMode !== null;
  ui.lastBatchState = batchState;

  if (ui.lastMode !== view.mode) {
    if (view.mode !== "capturing" && view.mode !== "ready") ui.menu = null;
    if (view.mode === "not_ready") {
      ui.checklist = null;
      ui.precheckEntered = false;
    }
    ui.lastMode = view.mode;
  }

  if (view.mode === "review") {
    const review = view.review;
    if (ui.review.key !== review.sessionId) {
      // 录制中"标记异常"选的标签带入验收: 作为人工补充的标签预选 (同一标签只出现一次).
      ui.review = { key: review.sessionId, completion: null, wearer: review.wearerDefault, tags: [...new Set(review.marks.map((m) => m.tag))], note: "" };
    }
  } else if (view.mode !== "not_ready" && view.precheck && ui.precheck.key !== view.batch.name) {
    const { task, target, meta = {} } = view.precheck;
    ui.precheck = {
      key: view.batch.name, task, target: target ? String(target) : "",
      instruction: meta.instruction || "", scene: meta.scene || "", hands: meta.hands || "both",
      maxSec: meta.maxSec ? String(meta.maxSec) : "", note: meta.note || "", errors: {},
    };
  }
  return createdBatch;
}

export function canEnterPrecheck(view) {
  return view.mode === "ready" && !!view.precheck;
}

function firstPending(checks) {
  return checks.find((check) => !check.pass && !check.blocked) ?? checks.find((check) => !check.pass) ?? null;
}

export function checklistSelection(ui, { checks }) {
  const first = firstPending(checks)?.id ?? null;
  const selected = ui.checklist;
  if (selected) {
    if (selected.id) {
      const check = checks.find((item) => item.id === selected.id);
      if (check?.pass === selected.pass) return { open: selected.id, active: selected.id };
    } else if (selected.first === first) {
      return { open: null, active: first };
    }
    // 当前项完成或前置状态改变时，恢复自动展开。
    ui.checklist = null;
  }
  return { open: first, active: first };
}

export function toggleCheck(ui, view, id) {
  const check = view.checks.find((item) => item.id === id);
  if (!check) return;
  ui.checklist = checklistSelection(ui, view).open === id
    ? { id: null, first: firstPending(view.checks)?.id ?? null }
    : { id, pass: check.pass };
}
