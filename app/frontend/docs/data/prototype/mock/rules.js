// B7 统一录制库规则 (后端文档 §4): 四源合并后的规范化事实, 待办判定, 行阶段与准入原因.
// 展示文案见 labels.js, 主按钮与守卫见 actions.js, 列表行组装见 summary.js.
import { replayValid } from "./files.js";

export const GATE_TRANSFER = "录制期间不回传, 避免占用链路和磁盘";
export const GATE_CLEANUP = "录制期间暂不可清理, 避免占用链路和磁盘";
export const OFFLINE = "未连接到机器人";
export const ONLY_SAVED = "仅已保存的录制可回传, 请先查看原因与取证指引";
export const UNFINALIZED_NO_DELETE = "录制未正常收尾, 系统不删除未收尾数据, 请按取证指引人工处理";
export const VIEWER_LOCK = "该段正在回放质检中, 请先关闭质检工作区";
export const legacyReason = (v) => `旧版录制格式 (schema v${v}), 不支持离线回放质检与平滑`;

const ACTIVE = new Set(["queued", "waiting", "running"]);

/** 进行中任务: 按录制编号索引 (派生平滑按源录制编号). */
export function activeJobIndex(jobs) {
  const map = new Map();
  for (const job of jobs) {
    for (const item of job.items) if (ACTIVE.has(item.state)) {
      const sourceId = job.options?.plan?.items.find((i) => i.session_id === item.sessionId)?.source_session_id || item.sessionId;
      map.set(sourceId, { job, item });
    }
  }
  return map;
}

const latest = (list) => (list && list.length ? list[list.length - 1] : null);

/** 四源合并后的规范化事实 (不含展示文案). */
export function facts(f, ctx) {
  const live = ctx.live.sessionId === f.id && ["recording", "saving", "unknown"].includes(ctx.live.state) ? ctx.live.state : null;
  let eff = "none";
  let statusUnknown = false;
  if (f.robot || f.raw) {
    if (f.robot?.unreadable || f.raw?.unreadable) eff = "unreadable";
    else if (live) {
      // B4 实时状态覆盖本机与板端文件状态; 探针离线或状态未知时保守阻止操作.
      statusUnknown = !ctx.robotOnline || live === "unknown";
      eff = statusUnknown ? "recording" : live;
    } else if (f.session.status === "recording" && f.session.closed_time_ns == null) {
      // 本机或板端文件未收尾: 探针在线且未在录该段 → 未正常收尾; 探针离线 → 状态未知.
      if (ctx.robotOnline && ctx.live.state !== "unknown") eff = "unfinalized";
      else { eff = "recording"; statusUnknown = true; }
    } else eff = f.session.status;
  }
  const unreadable = eff === "unreadable" || !!f.raw?.unreadable;
  const readable = (f.raw && !f.raw.unreadable) || (f.robot && !f.robot.unreadable);
  const session = readable ? f.session : null;
  const localState = f.raw ? "present" : f.incoming ? "partial" : "none";
  const localVerified = !!f.raw && f.transfer?.status === "complete" && f.transfer.host === ctx.robotHost && f.transfer.remote_root === ctx.remoteRoot;
  const legacy = !!session && session.schema_version !== 6;
  const cacheOnly = !f.raw && !!f.replay;
  const active = ctx.jobs.get(f.id) || null;
  const transferJob = active && active.job.kind === "transfer" ? active : null;
  const partial = localState === "partial" && !transferJob;
  const qcLatest = latest(f.qc);
  const sheet = f.sheet;
  const batch = sheet ? ctx.batches[sheet.batchId] : null;
  const acc = latest(sheet?.acceptances);
  const inProgress = eff === "recording" || eff === "saving" || statusUnknown;
  const hasCopy = !!f.robot || !!f.raw;
  return {
    f, session, eff, statusUnknown, unreadable, localState, localVerified, legacy, cacheOnly, partial, active, transferJob,
    qcLatest, sheet, batch, acc, inProgress, hasCopy, archived: !!f.archive,
    redoRequest: ctx.redoRequests?.[f.id] || null, replayValid: replayValid(f, ctx.replayOptions),
    viewerLocked: ctx.viewers.has(f.id),
    robotState: !f.robot ? "none" : ctx.robotOnline ? eff : "offline",
    gate: ctx.live.state !== "idle" && !ctx.allowDuringRecording,
    robotOnline: ctx.robotOnline,
  };
}

// ---------- 待办分项 (§4.3) ----------
export const isPendingTransfer = (x) => x.eff === "saved" && x.localState !== "present";
export const isPendingQc = (x) => x.localState === "present" && !x.qcLatest && !x.legacy && !x.unreadable;
// 无记录单: 非进行中, 非损坏, 且仍有原始数据 (孤立缓存没有可补记的录制).
export const isPendingDeferred = (x) => (x.sheet ? x.sheet.status === "deferred" : !x.inProgress && !x.unreadable && !x.cacheOnly);
export const isPendingCleanup = (x) => x.hasCopy && (x.archived || (x.qcLatest?.conclusion === "rejected" && !!x.qcLatest.reason.trim()));
export const isAbnormal = (x) => ["incomplete", "unfinalized"].includes(x.eff) || x.unreadable || x.legacy || x.partial || x.cacheOnly || x.statusUnknown;

export function stageOf(x) {
  if (x.inProgress) return "in_progress";
  if (x.unreadable) return "corrupted";
  if (x.eff === "incomplete" || x.eff === "unfinalized" || x.legacy || x.cacheOnly || x.partial) return "abnormal";
  if (x.transferJob) return "transferring";
  if (x.eff === "saved" && x.localState !== "present") return "pending_transfer";
  if (x.localState === "present" && !x.qcLatest) return "pending_qc";
  if (x.qcLatest && !x.archived) return "pending_archive";
  if (x.archived) return "archived";
  return "gone";
}

/** 采集结论 capture_outcome (§4.3). */
export function captureOutcome(x) {
  if (!x.sheet) return "无记录单";
  if (x.sheet.status === "pending_accept") return "待验收";
  if (x.sheet.status === "deferred" || !x.acc?.outcome) return "待补记";
  return x.acc.outcome;
}

// ---------- 准入原因 (行按钮守卫, 写命令与清理计划共用) ----------
/** 资源锁: 同一段同时只允许一个长任务. */
export function lockReason(x) {
  if (!x.active) return null;
  return x.active.job.kind === "transfer" ? "该段正在回传, 请稍后再试" : "该段正在执行任务, 请稍后再试";
}

/** 回传准入: 只回传 saved; 录制闸门; 板端在线; 未被任务锁定. null 表示允许. */
export function transferBlock(x) {
  if (x.eff === "incomplete" || x.eff === "unfinalized") return ONLY_SAVED;
  if (x.inProgress) return "录制尚未结束";
  if (!x.f.robot) return "板端已无该录制";
  if (x.eff !== "saved") return "板端录制不可读";
  if (x.localState === "present") return "本机已有副本, 无需回传";
  if (x.gate) return GATE_TRANSFER;
  if (!x.robotOnline) return OFFLINE;
  return lockReason(x);
}
