// 写操作 (REST POST / PUT): 统一校验单操作端租约 (只读端返回 403 NOT_OPERATOR), 再执行业务守卫.
// 返回 { ok, ... } 或 { error: ErrorDetail(code, object, problem, next_step, field?) }.
import { batchRedoCount, currentContext } from "./context.js";
import { checkExecute, createPlan } from "./cleanup.js";
import { makeSession } from "./files.js";
import { mb } from "./format.js";
import { cancelItem, createJob } from "./jobs.js";
import { emptyDraft, qcView, warningKey } from "./qc.js";
import { facts, legacyReason, transferBlock } from "./rules.js";
import { hasErrors, parseRanges, validateArchive, validateQc, validateSheet, validateSmooth } from "./validate.js";

const E = (code, object, problem, next_step, extra = {}) => ({ error: { code, object, problem, next_step, ...extra } });
const INVALID = (object, fields) => E("VALIDATION", object, "提交校验未通过", "按提示修改", { fields });
const NOT_OPERATOR = E("NOT_OPERATOR", "当前窗口", "只读观看, 不能执行写操作", "请先在顶部栏点击\"接管操作\"");

/** 只读端也允许的命令 (GET 与离线查看器浏览). */
const READ_ONLY_OK = new Set(["replay_open", "replay_close", "replay_heartbeat", "refresh", "claim_operator", "dismiss_notice"]);

export function runCommand(env, name, args = {}) {
  const { state, ctx } = env;
  if (state.readOnly && !READ_ONLY_OK.has(name)) return NOT_OPERATOR;
  const fact = (id) => state.facts.find((f) => f.id === id);
  const need = (id) => fact(id) || null;
  const handler = HANDLERS[name];
  if (!handler) return E("UNKNOWN", name, "未知命令", "—");
  return handler({ state, ctx: ctx(), fact, need, env }, args);
}

const HANDLERS = {
  // ---------- B9 回传 ----------
  transfer({ state, ctx, fact }, { targets = [] }) {
    const ok = [];
    const skipped = [];
    for (const id of targets) {
      const f = fact(id);
      const reason = f ? transferBlock(facts(f, ctx)) : "录制不存在";
      if (reason) skipped.push({ sessionId: id, reason });
      else ok.push(id);
    }
    if (!ok.length) {
      const first = skipped[0];
      return E("NOTHING_TO_TRANSFER", targets.length > 1 ? `所选 ${targets.length} 段` : first?.sessionId, first?.reason || "没有可回传的录制", "核对所选录制的状态", { skipped });
    }
    const job = createJob(state, "transfer", ok, { skipped });
    job.batch = targets.length > 1;
    return { ok: true, jobId: job.id, accepted: ok.length, skipped };
  },
  resume_transfer(env, { id }) { return HANDLERS.transfer(env, { targets: [id] }); },
  retry_failed(env, { noticeId }) {
    const n = env.state.notices.find((x) => x.id === noticeId);
    if (!n) return E("NOT_FOUND", "汇总", "汇总已过期", "刷新列表");
    env.state.notices = env.state.notices.filter((x) => x !== n);
    return HANDLERS.transfer(env, { targets: n.failed.map((x) => x.sessionId) });
  },
  cancel_job({ state, ctx }, { sessionId }) {
    const job = ctx.jobs.get(sessionId)?.job;
    if (!job || !cancelItem(state, job, sessionId)) return E("NOT_CANCELLABLE", sessionId, "任务已结束或不可取消", "刷新列表核对");
    return { ok: true };
  },

  // ---------- B7 补记 / 修订 (只追加修订, 不覆盖) ----------
  supplement({ state, fact }, { id, outcome, wearer, note }) {
    const f = fact(id);
    if (!f) return E("NOT_FOUND", id, "录制不存在", "刷新列表");
    if (f.sheet?.status === "pending_accept") return E("PENDING_ACCEPT", id, "该段正在采集页验收", "请在采集页完成");
    const errors = validateSheet({ outcome, wearer });
    if (hasErrors(errors)) return INVALID("记录单", errors);
    if (!f.sheet) {
      // 无记录单录制: 先在导入占位批次下补建锚点行 (origin=imported), 再追加修订.
      f.sheet = { batchId: "imported", seq: 0, status: "accepted", runId: null, configHash: null, acceptances: [], marks: [], origin: "imported" };
    }
    const revision = f.sheet.acceptances.length + 1;
    f.sheet.acceptances.push({ revision, outcome, wearer: wearer.trim(), device: state.batches[f.sheet.batchId]?.device || null, note: (note || "").trim(), at: state.now() });
    if (f.sheet.status === "deferred") f.sheet.status = "accepted";
    return { ok: true, revision };
  },

  // ---------- 归档 (仅记录, 不拷贝) ----------
  archive({ state, ctx, fact }, { id, confirmed, operator, location }) {
    const f = fact(id);
    if (!f) return E("NOT_FOUND", id, "录制不存在", "刷新列表");
    const x = facts(f, ctx);
    const errors = validateArchive({ confirmed, operator });
    if (hasErrors(errors)) return INVALID("归档", errors);
    if (!x.qcLatest && !x.legacy) return E("QC_REQUIRED", id, "尚未完成回放质检", "请先完成回放质检");
    f.archive = { operator: operator.trim(), location: (location || "").trim(), at: state.now() };
    state.lastOperator = operator.trim();
    return { ok: true };
  },

  // ---------- 安排重采 (联动 B6 批次待重采 +1) ----------
  redo({ state, ctx, fact }, { id }) {
    const f = fact(id);
    const x = f && facts(f, ctx);
    const existing = state.redoRequests[id];
    if (existing) {
      const batch = state.batches[existing.batch_id];
      return { ok: true, already: true, batch: batch.name, batch_closed: batch.state === "closed", redo: batchRedoCount(state, batch.id) };
    }
    if (!x?.qcLatest || x.qcLatest.conclusion !== "rejected") return E("NOT_REJECTED", id, "仅质检不合格的录制可安排重采", "先完成质检");
    if (f.sheet?.status === "redo") return E("FIELD_REDO", id, "采集现场已标记需重采, 已计入批次待重采", "无需重复安排");
    if (!x.batch || x.batch.imported) return E("NO_BATCH", id, "该录制无采集批次, 无法安排重采", "在采集页新建批次重新采集");
    state.redoRequests[id] = { session_id: id, batch_id: x.batch.id, qc_revision: x.qcLatest.revision, created_at: state.now(), reason: x.qcLatest.reason };
    f.events.push({ kind: "redo_requested", at: state.now(), text: `已安排重采 · ${x.qcLatest.reason}` });
    return { ok: true, batch: x.batch.name, batch_closed: x.batch.state === "closed", redo: batchRedoCount(state, x.batch.id) };
  },

  // ---------- 平滑 (高级, 异步) ----------
  smooth({ state, ctx, fact }, { id, sigma_ms, gap_ms }) {
    const f = fact(id);
    const x = f && facts(f, ctx);
    if (!x?.f.raw) return E("NO_RAW", id, "本机无原始数据", "请先回传");
    if (x.legacy) return E("LEGACY", id, legacyReason(x.session.schema_version), "—");
    const errors = validateSmooth({ sigma: sigma_ms, gap: gap_ms });
    if (hasErrors(errors)) return INVALID("平滑参数", errors);
    const s = Number(sigma_ms);
    const g = Number(gap_ms);
    if (f.derived.some((d) => d.sigma === s)) return E("EXISTS", `${id}_upper_gaussian${s}ms`, "已存在同参数派生版本", "先清理该派生或换一个 sigma", { field: "sigma" });
    if (x.active) return E("LOCKED", id, "该段正在执行任务", "请稍后再试");
    const job = createJob(state, "smooth", [id], { sigma_ms: s, gap_ms: g });
    return { ok: true, jobId: job.id };
  },

  // ---------- B8 离线回放 ----------
  replay_open({ state, ctx, fact }, { id }) {
    const f = fact(id);
    const x = f && facts(f, ctx);
    if (!x?.f.raw) return E("NO_RAW", id, "本机无原始数据", "请先回传");
    if (x.legacy) return E("LEGACY", id, legacyReason(x.session.schema_version), "—");
    if (state.demo.replayEnvMissing) return { ok: true, state: "env_missing" };
    if (x.replayValid) {
      if (!state.viewers.has(id)) {
        state.viewers.set(id, `v${++state.viewerSeq}`);
        // 同时最多 2 个活跃查看器, 超出按 LRU 回收.
        while (state.viewers.size > 2) state.viewers.delete(state.viewers.keys().next().value);
      }
      return { ok: true, state: "ready", viewer_id: state.viewers.get(id) };
    }
    if (x.active?.job.kind === "replay_build") return { ok: true, state: "building", job_id: x.active.job.id };
    if (x.active) return E("LOCKED", id, "该段正在执行任务", "请稍后再试");
    if (x.viewerLocked) return E("VIEWER_LOCK", id, "旧回放正在使用，无法重建缓存", "先关闭回放后重新加载");
    if (state.readOnly) return NOT_OPERATOR; // 触发构建缓存需写磁盘, 受操作端租约控制
    delete state.replayFailures[id];
    const job = createJob(state, "replay_build", [id]);
    return { ok: true, state: "building", job_id: job.id };
  },
  replay_close({ state }, { id }) {
    state.viewers.delete(id);
    state.demo.viewerExited = false;
    return { ok: true };
  },
  replay_heartbeat() { return { ok: true }; },

  // ---------- B8 质检草稿与结论 ----------
  qc_ack({ state, fact }, { id, key, acked }) {
    const f = fact(id);
    if (!f || !facts(f, currentContext(state)).replayValid) return E("NO_REPORT", id, "回放报告未生成", "等待生成完成");
    const draft = (state.qcDrafts[id] ||= emptyDraft());
    const valid = f.replay.warnings.some((w, i) => warningKey(i, w.en) === key);
    if (!valid) return E("STALE_WARNING", "告警", "告警已失效 (回放缓存已重建)", "刷新质检工作区");
    if (acked) draft.acked[key] = f.replay.rrd_sha256;
    else delete draft.acked[key];
    return { ok: true };
  },
  qc_l3({ state }, { id, key, checked, all }) {
    const draft = (state.qcDrafts[id] ||= emptyDraft());
    if (all) for (const k of all) draft.l3[k] = true;
    else draft.l3[key] = !!checked;
    return { ok: true };
  },
  qc_save({ state, ctx, fact }, { id, conclusion, reason, ranges, operator }) {
    const f = fact(id);
    if (!f) return E("NOT_FOUND", id, "录制不存在", "刷新列表");
    const view = qcView(f, ctx, state);
    const errors = validateQc(view.l1.warnings, { conclusion, reason, ranges, operator });
    if (hasErrors(errors)) return INVALID("质检结论", errors);
    const draft = state.qcDrafts[id] || emptyDraft();
    f.qc.push({
      revision: f.qc.length + 1, conclusion, reason: (reason || "").trim(), ranges: conclusion === "conditional" ? parseRanges(ranges) : [],
      operator: operator.trim(), at: state.now(), l3: { ...draft.l3 }, acked: Object.keys(draft.acked),
    });
    state.lastOperator = operator.trim();
    return { ok: true, revision: f.qc.length };
  },

  // ---------- 两阶段清理 ----------
  cleanup_plan({ state, ctx }, { scope, targets }) {
    const res = createPlan(state, ctx, scope, targets);
    return res.error ? { error: res.error } : { ok: true, plan: res.plan };
  },
  cleanup_execute({ state }, { planId, ack, confirmText }) {
    const problem = checkExecute(state, planId, ack || [], confirmText);
    if (problem) return { error: problem };
    const plan = state.plans[planId];
    delete state.plans[planId]; // 计划只能执行一次
    const job = createJob(state, "cleanup", plan.items.map((i) => i.session_id), { plan });
    return { ok: true, jobId: job.id };
  },

  // ---------- 其他 ----------
  refresh() { return { ok: true }; },
  claim_operator({ state }) { state.readOnly = false; return { ok: true }; },
  dismiss_notice({ state }, { id }) { state.notices = state.notices.filter((n) => n.id !== id); return { ok: true }; },
};

/** 演示: 采集页录制一段 (B6 / B4 实时状态). */
export function finishRecording(state, f, durS) {
  const ego = f.session.ego_enabled;
  f.session = makeSession({ id: f.id, startMs: f.startMs, durS, task: f.session.task, ego });
  f.bytes = mb(durS * (ego ? 16 : 8));
}
