// 首页列表 (后端文档 §4.1): RecordingSummaryView 组装, 标签页 / 子筛选 / 位置 / 批次 / 关键字筛选与待办计数.
import { actionsFor, derivedActions, rowJob, selectBlock } from "./actions.js";
import { location, progressCells, qcText, qcTone, stagePill } from "./labels.js";
import { captureOutcome, facts, isAbnormal, isPendingCleanup, isPendingDeferred, isPendingQc, isPendingTransfer, stageOf } from "./rules.js";

const derivedLabel = (sigma) => `派生 · 上半身平滑 ${sigma}ms`;

function derivedRows(f, x) {
  const rows = f.derived.map((d) => ({
    derived_id: d.id, source_session_id: f.id, label: derivedLabel(d.sigma), bytes: d.bytes, created_at: d.createdAt, sigma_ms: d.sigma, gap_ms: d.gap,
    actions: derivedActions(x),
  }));
  const job = x.active?.job.kind === "smooth" ? x.active : null;
  if (job) {
    const sigma = job.job.options.sigma_ms;
    rows.push({ derived_id: `${f.id}_upper_gaussian${sigma}ms`, source_session_id: f.id, pending: true, label: derivedLabel(sigma), stageText: job.item.stageText, progress: job.item.progress, jobId: job.job.id });
  }
  return rows;
}

/** 首页列表行 RecordingSummaryView. */
export function summarize(f, ctx) {
  const x = facts(f, ctx);
  const stage = stageOf(x);
  const s = x.session;
  const { primary, secondary } = actionsFor(x, stage);
  // 副本已清理时, 时长取业务库锚点行 (segments.duration_s 等取自 session.json).
  const known = s || (x.sheet && !x.unreadable ? f.session : null);
  const durationS = known?.closed_time_ns ? (known.closed_time_ns - known.start_time_ns) / 1000 : x.inProgress ? (ctx.now - f.startMs) / 1000 : null;
  const bytes = f.raw || f.robot ? f.bytes : f.incoming ? f.incoming.bytes : f.replay ? f.replay.rrd_bytes : f.bytes;
  const blocked = selectBlock(x);
  const c = x.qcLatest?.conclusion;
  return {
    session_id: f.id,
    started_at: f.startMs,
    duration_s: durationS,
    total_bytes: bytes,
    task_name: x.batch?.task || s?.task || f.session.task,
    batch_id: x.sheet?.batchId ?? null,
    batch_name: x.batch?.name ?? null,
    trial: !!x.batch?.trial,
    has_sheet: !!x.sheet,
    wearer: x.acc?.wearer || x.batch?.wearer || null,
    device: x.batch?.device || null,
    ego_enabled: s ? s.ego_enabled : null,
    mark_count: x.sheet?.marks.length || 0,
    robot_state: x.robotState,
    last_known_robot_state: x.eff,
    schema_version: s?.schema_version ?? null,
    legacy_schema: x.legacy,
    segment_status: x.sheet?.status ?? "none",
    local_state: x.localState,
    local_verified: x.localVerified,
    location: location(x),
    replay_state: x.replayValid ? "complete" : f.replay ? "stale" : x.active?.job.kind === "replay_build" ? "building" : "none",
    capture_outcome: captureOutcome(x),
    qc_conclusion: c ?? null,
    qc_text: c ? qcText(c) : x.legacy ? "不适用" : x.localState === "present" || x.eff === "saved" ? "待质检" : "—",
    qc_tone: qcTone(c),
    archived: x.archived,
    stage,
    stage_pill: stagePill(x, stage),
    progress_cells: progressCells(x),
    flags: [x.sheet?.status === "redo" && "field_redo", x.statusUnknown && "status_unknown"].filter(Boolean),
    next_action: primary,
    actions: secondary,
    active_job: rowJob(x),
    derived: derivedRows(f, x),
    selectable_for_batch: !blocked,
    select_disabled_reason: blocked,
    // 列表筛选与计数用的分项 (后端内部字段, 前端不使用).
    _todo: { transfer: isPendingTransfer(x), qc: isPendingQc(x), deferred: isPendingDeferred(x), cleanup: isPendingCleanup(x) },
    _abnormal: isAbnormal(x),
    _search: [f.id, x.batch?.task, s?.task, x.batch?.name, x.acc?.wearer, x.batch?.wearer, x.acc?.note].filter(Boolean).join(" ").toLowerCase(),
    _local: x.localState !== "none" || x.cacheOnly,
    _remoteOnly: !!f.robot && x.localState !== "present",
  };
}

/** 标签页, 子筛选, 位置, 批次与关键字筛选 (后端过滤). */
export function filterRows(rows, p) {
  return rows.filter((r) => {
    const todo = r._todo;
    const pending = todo.transfer || todo.qc || todo.deferred || todo.cleanup || r.stage === "transferring";
    if (p.tab === "pending" && !pending) return false;
    if (p.tab === "abnormal" && !r._abnormal) return false;
    if (p.tab === "pending" && p.subfilter && !todo[p.subfilter]) return false;
    if (p.location === "local" && !r._local) return false;
    if (p.location === "remote" && !r._remoteOnly) return false;
    if (p.batch === "__none__" && r.has_sheet && r.batch_id !== "imported") return false;
    // 采集页链接传批次名; 同时兼容菜单及已有链接中的批次 ID.
    if (p.batch && p.batch !== "__none__" && r.batch_id !== p.batch && r.batch_name !== p.batch) return false;
    if (p.q && !r._search.includes(p.q.trim().toLowerCase())) return false;
    return true;
  });
}

export function countTodo(rows) {
  const c = { transfer: 0, qc: 0, deferred: 0, cleanup: 0 };
  for (const r of rows) for (const k of Object.keys(c)) if (r._todo[k]) c[k] += 1;
  return { ...c, total: c.transfer + c.qc + c.deferred + c.cleanup };
}
