// 行主按钮 next_action 与次要动作 actions[] (后端文档 §4.2): 每个动作带启用状态, 禁用原因与诊断入口.
import { GATE_CLEANUP, OFFLINE, UNFINALIZED_NO_DELETE, VIEWER_LOCK, isPendingDeferred, legacyReason, lockReason, transferBlock } from "./rules.js";

const act = (id, label, extra = {}) => ({ id, label, enabled: true, disabled_reason: null, diagnostic_target: null, ...extra });
const off = (a, reason, diag = null) => ({ ...a, enabled: false, disabled_reason: reason, diagnostic_target: diag });
const list = (...items) => items.filter(Boolean);
const placeholder = (label, reason) => ({ ...off(act("none", label), reason), placeholder: true });

function guardTransfer(a, x) {
  const reason = transferBlock(x);
  return reason ? off(a, reason, reason === OFFLINE ? "robot_ssh" : null) : a;
}
/** "清理…" 入口: 只拦截对全部范围都不可执行的情形, 单项范围的拒绝由清理计划给出. */
function guardCleanup(a, x) {
  if (x.eff === "unfinalized") return off(a, UNFINALIZED_NO_DELETE);
  if (x.inProgress || x.unreadable) return off(a, "录制未明确结束或元数据损坏, 不可清理");
  if (x.gate) return off(a, GATE_CLEANUP);
  const lock = lockReason(x);
  if (lock) return off(a, lock);
  if (!x.robotOnline && x.f.robot && !x.f.raw && !x.f.incoming && !x.f.replay && !x.f.derived.length) return off(a, OFFLINE, "robot_ssh");
  return a;
}
function guardLocal(a, x) {
  if (!x.f.raw) return off(a, "本机无原始数据, 请先回传");
  if (x.legacy) return off(a, legacyReason(x.session.schema_version));
  if (x.active && x.active.job.kind !== "replay_build") return off(a, lockReason(x));
  return a;
}

/** 安排重采 (仅质检不合格); 行主按钮与质检页保存后共用. */
export function redoAction(x) {
  const a = act("redo", x.redoRequest ? "已安排重采" : "安排重采", { primary: true });
  if (x.sheet?.status === "redo") return off(a, "采集现场已标记需重采, 已计入批次待重采");
  if (!x.batch || x.batch.imported) return off(a, "该录制无采集批次, 无法安排重采");
  if (x.redoRequest) return off(a, `已安排重采, 批次「${x.batch.name}」待重采已 +1`);
  return a;
}

/** 主按钮与次要动作. 主按钮 null 表示行内进度条替换主按钮位. */
export function actionsFor(x, stage) {
  const detail = act("detail", "查看详情");
  const supplement = isPendingDeferred(x) ? act("supplement", "补填记录单") : null;
  const cleanup = guardCleanup(act("cleanup", "清理…"), x);
  const qc = guardLocal(act("qc", "回放质检"), x);
  const smooth = guardLocal(act("smooth", "生成平滑版本"), x);
  const cleanupCache = x.f.replay ? (x.viewerLocked ? off(act("cleanup_cache", "清理回放缓存"), VIEWER_LOCK) : guardCleanup(act("cleanup_cache", "清理回放缓存"), x)) : null;
  const activeJob = x.active && x.active.job.kind !== "smooth" ? x.active : null;

  if (x.inProgress) {
    const reason = x.statusUnknown ? "录制状态未知 (板端探针离线), 暂不可回传与清理" : "录制尚未结束, 暂不可回传与清理";
    return { primary: placeholder(x.statusUnknown ? "状态未知" : x.eff === "saving" ? "保存中" : "录制中", reason), secondary: list(detail) };
  }
  if (x.unreadable) return { primary: placeholder("元数据损坏", "session.json 无法解析, 禁止回传与清理, 请查看详情"), secondary: list(detail) };
  if (activeJob) {
    const kind = activeJob.job.kind;
    const cancel = kind === "transfer" ? act("cancel_transfer", "取消回传") : kind === "replay_build" ? act("cancel_job", "取消生成回放") : null;
    return { primary: null, secondary: list(cancel, detail) };
  }
  if (x.eff === "unfinalized") return { primary: act("forensic", "查看原因与取证指引", { primary: true }), secondary: list(detail, supplement, cleanup) };
  if (x.eff === "incomplete") return { primary: act("forensic", "查看原因与取证指引", { primary: true }), secondary: list(guardTransfer(act("transfer", "回传"), x), detail, supplement, cleanup) };
  if (x.partial) {
    if (x.eff === "saved") return { primary: guardTransfer(act("resume_transfer", "继续", { primary: true }), x), secondary: list(guardCleanup(act("cleanup_incoming", "清理暂存"), x), detail, supplement) };
    return { primary: act("cleanup", "清理…", { primary: true }), secondary: list(guardTransfer(act("resume_transfer", "继续下载"), x), detail) };
  }
  if (x.cacheOnly) return { primary: { ...cleanupCache, label: "清理…", primary: true }, secondary: list(detail) };
  if (x.legacy) {
    if (x.eff === "saved" && x.localState !== "present") {
      return { primary: guardTransfer(act("transfer", "回传", { primary: true }), x), secondary: list(detail, supplement, !x.archived && act("archive", "标记已归档"), qc, smooth, cleanup) };
    }
    const archive = x.archived ? null : act("archive", "标记已归档", { primary: true });
    return { primary: archive || (x.hasCopy ? { ...cleanup, primary: true } : null), secondary: list(detail, supplement, qc, smooth, archive && x.hasCopy ? cleanup : null) };
  }
  switch (stage) {
    case "pending_transfer": return { primary: guardTransfer(act("transfer", "回传", { primary: true }), x), secondary: list(detail, supplement, cleanup) };
    case "pending_qc": return { primary: { ...qc, primary: true }, secondary: list(supplement || act("supplement", "修订记录单"), cleanupCache, smooth, cleanup, detail) };
    case "pending_archive": {
      const c = x.qcLatest.conclusion;
      if (c === "passed") return { primary: act("archive", "标记已归档", { primary: true }), secondary: list(qc, smooth, supplement, cleanup, detail) };
      if (c === "conditional") return { primary: act("view_warnings", "查看告警", { primary: true }), secondary: list(act("archive", "标记已归档"), qc, smooth, supplement, cleanup, detail) };
      return { primary: redoAction(x), secondary: list(cleanup, qc, supplement, detail) };
    }
    case "archived":
      return { primary: x.hasCopy ? { ...cleanup, primary: true } : null, secondary: list(detail, supplement, x.f.raw ? qc : null, x.f.raw ? smooth : null) };
    default: return { primary: null, secondary: list(detail, supplement) };
  }
}

/** 派生子行的动作 (查看指标, 清理派生). */
export const derivedActions = (x) => [
  act("derived_detail", "查看指标"),
  x.gate ? off(act("cleanup_processed", "清理派生"), GATE_CLEANUP) : act("cleanup_processed", "清理派生"),
];

/** 批量勾选准入. null 表示可选入. */
export function selectBlock(x) {
  if (x.inProgress) return "录制尚未结束, 不可选入批量操作";
  if (x.unreadable) return "元数据损坏, 不可回传与清理";
  return x.active && x.active.job.kind !== "smooth" ? lockReason(x) : null;
}

/** 行内任务进度 (主按钮位替换为进度条 + 阶段文字 + 取消). */
export function rowJob(x) {
  if (!x.active || x.active.job.kind === "smooth") return null;
  const { job, item } = x.active;
  return { jobId: job.id, kind: job.kind, state: item.state, stageText: item.stageText, progress: item.progress, cancellable: job.kind !== "cleanup" };
}
