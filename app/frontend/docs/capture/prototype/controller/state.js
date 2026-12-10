// 局部界面状态独立于后端的就绪状态。
export function createUiState() {
  return {
    checklist: null,
    menu: null,
    logFilter: "all",
    review: { key: null, completion: null, tags: [], note: "" },
    precheck: null,
    precheckEntered: false,
    nameDraft: null,
    dialog: null,
    lastMode: null,
    lastBatchState: null,
  };
}

export function resetTransientState(ui) {
  Object.assign(ui, { dialog: null, menu: null, nameDraft: null, checklist: null, precheck: null, precheckEntered: false, lastMode: null, lastBatchState: null });
}

export function syncUiState(ui, view) {
  const batchState = view.batch?.state ?? null;
  const createdBatch = batchState === "draft" && ui.lastBatchState === null && ui.lastMode !== null;
  ui.lastBatchState = batchState;
  // 从进入 draft 到离开 draft 是同一个表单; 改名或暂时未就绪都不重置它.
  if (batchState !== "draft") ui.precheck = null;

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
      ui.review = { key: review.sessionId, completion: null, tags: [...new Set(review.marks.map((m) => m.tag))], note: "" };
    }
  } else if (view.mode !== "not_ready" && view.precheck && (!ui.precheck || ui.precheck.taskId !== view.precheck.taskId)) {
    // 任务在批次条下拉中改选时, 计划段数换成新任务的剩余段数; 其余已填内容保留.
    const { taskId, target, wearer, meta = {} } = view.precheck;
    const prev = ui.precheck;
    ui.precheck = prev ? { ...prev, taskId, target: target ? String(target) : "", errors: {} } : {
      taskId, target: target ? String(target) : "", wearer,
      instruction: meta.instruction || "", scene: meta.scene || "", hands: meta.hands || "both",
      maxSec: meta.maxSec ? String(meta.maxSec) : "", note: meta.note || "", errors: {},
    };
  }
  return createdBatch;
}

export function canEnterPrecheck(view) {
  return view.mode === "ready" && !!view.precheck;
}

// 准备清单全部通过后的去向: 绑定了任务 → 批次前检查; 体验一段 → 跳过批次前检查, 直接开始体验 (进入单段采集流程).
export function checklistNext(view) {
  if (view.mode !== "ready" || !view.batch || view.batch.state !== "draft") return null;
  if (view.batch.trial) return "trial";
  return view.precheck ? "precheck" : null;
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
