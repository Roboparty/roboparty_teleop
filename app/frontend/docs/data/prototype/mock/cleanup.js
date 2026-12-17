// B9 两阶段清理 (后端文档 §5.5): 选择范围 → 冻结计划 (可执行项 / 被拒项 / 风险) → 确认执行 (逐项复核指纹, 已删不回滚).
import { currentContext } from "./context.js";
import { LOCAL_ROOT, REMOTE_ROOT } from "./files.js";
import { fmtBytes } from "./format.js";
import { GATE_CLEANUP, OFFLINE, UNFINALIZED_NO_DELETE, VIEWER_LOCK, facts, lockReason } from "./rules.js";

export const PLAN_TTL_MS = 10 * 60e3;

/** 清理范围. brief 为时间线等处的短文案 (缺省同 label). */
export const SCOPES = {
  robot: { label: "删除板端副本", desc: "板端释放空间, 本机不受影响", location: "板端" },
  cache: { label: "仅清理回放缓存", brief: "清理回放缓存", desc: "可随时重新生成", location: "本机" },
  local: { label: "删除本机录制及缓存", desc: "清理本机原始数据, 回放缓存, 暂存与传输记录; 板端不受影响", location: "本机" },
  processed: { label: "清理派生后处理", desc: "仅清理平滑派生产物, 原始数据不变", location: "本机" },
};

const PERMANENT = "下载时已校验不是备份. 删除永久, 没有回收站";

/** 目录指纹 (模拟 deletion_plan 的文件清单与字节数): 计划生成后任何文件变化都会改变指纹. */
const fingerprint = (f, scope, id) => JSON.stringify(scope === "processed"
  ? f.derived.find((d) => d.id === id)
  : [f.robot, f.raw, f.bytes, f.session, f.sourceHashes, f.incoming, f.replayFile, f.transfer]);

/** 某一范围下, 单条录制涉及的待删对象 (路径与字节数); 无对象时返回 null. */
function objectsFor(f, scope, remoteRoot = REMOTE_ROOT) {
  if (scope === "robot") return f.robot ? [{ path: `${remoteRoot}/${f.id}`, bytes: f.bytes }] : null;
  if (scope === "cache") return f.replay ? [{ path: `${LOCAL_ROOT}/replay/${f.id}`, bytes: f.replay.rrd_bytes }] : null;
  if (scope === "local") {
    const out = [];
    if (f.raw) out.push({ path: `${LOCAL_ROOT}/raw/${f.id}`, bytes: f.bytes });
    if (f.incoming) out.push({ path: `${LOCAL_ROOT}/.incoming/${f.id}`, bytes: f.incoming.bytes });
    if (f.replay) out.push({ path: `${LOCAL_ROOT}/replay/${f.id}`, bytes: f.replay.rrd_bytes });
    if (f.transfer) out.push({ path: `${LOCAL_ROOT}/transfers/${f.id}.json`, bytes: 4096 });
    return out.length ? out : null;
  }
  return null;
}

/** 被拒原因 (不进入可执行项). 与 transfer.deletion_plan 的拒绝规则一致. */
function blockReason(x, scope) {
  if (x.inProgress) return x.statusUnknown ? "录制状态未知, 不可清理" : x.eff === "saving" ? "保存中, 不可清理" : "录制中, 不可清理";
  if (x.eff === "unfinalized") return UNFINALIZED_NO_DELETE;
  if (x.unreadable) return "元数据损坏, 不可清理";
  if (x.active) return lockReason(x);
  if (x.gate) return GATE_CLEANUP;
  if (scope === "robot" && !x.f.robot) return "板端无该录制";
  if (scope === "robot" && !x.robotOnline) return OFFLINE;
  if ((scope === "cache" || scope === "local") && x.viewerLocked) return VIEWER_LOCK;
  if (scope === "cache" && !x.f.replay) return "无回放缓存";
  if (scope === "local" && !objectsFor(x.f, "local")) return "本机无该录制";
  return null;
}

/** 第一步: 各清理范围对所选录制的适用情况 (可执行段数). 派生范围只在选中派生项时出现. */
export function scopeOptions(state, ctx, targets, derivedIds = []) {
  if (derivedIds.length) {
    return [{ id: "processed", ...SCOPES.processed, available: derivedIds.length, total: derivedIds.length, reason: null }];
  }
  return ["robot", "cache", "local"].map((scope) => {
    let available = 0;
    let firstReason = null;
    for (const id of targets) {
      const f = state.facts.find((r) => r.id === id);
      if (!f) continue;
      const reason = blockReason(facts(f, ctx), scope);
      if (!reason) available += 1;
      else firstReason = firstReason || reason;
    }
    return { id: scope, ...SCOPES[scope], available, total: targets.length, reason: available ? null : firstReason };
  });
}

/** 第二步: 生成冻结计划. targets 必须为非空显式列表 (严禁空选择, 通配符与预选). */
export function createPlan(state, ctx, scope, targets) {
  if (!SCOPES[scope]) return { error: { code: "BAD_SCOPE", object: "清理范围", problem: "未知的清理范围", next_step: "重新选择" } };
  if (!Array.isArray(targets) || !targets.length || targets.some((t) => !t || t.includes("*") || t.includes("/"))) {
    return { error: { code: "EMPTY_TARGETS", object: "清理计划", problem: "未选择录制或包含非法编号", next_step: "请在列表中逐条勾选要清理的录制" } };
  }
  const items = [];
  const blocked = [];
  const risk = { NO_LOCAL_COPY: [], NOT_ARCHIVED: [], NOT_INSPECTED: [], INCOMPLETE_NOT_FORENSIC: [] };

  if (scope === "processed") {
    for (const did of targets) {
      const src = state.facts.find((f) => f.derived.some((d) => d.id === did));
      const d = src?.derived.find((x) => x.id === did);
      if (!d) { blocked.push({ session_id: did, reason: "未在本系统登记的派生目录" }); continue; }
      const x = facts(src, ctx);
      const reason = blockReason(x, scope);
      if (reason) { blocked.push({ session_id: did, reason }); continue; }
      items.push({ session_id: did, source_session_id: src.id, objects: [{ path: `${LOCAL_ROOT}/processed/${did}`, bytes: d.bytes }], bytes: d.bytes, fingerprint: fingerprint(src, scope, did) });
    }
  } else {
    for (const id of targets) {
      const f = state.facts.find((r) => r.id === id);
      if (!f) { blocked.push({ session_id: id, reason: "录制不存在, 请刷新列表" }); continue; }
      const x = facts(f, ctx);
      const reason = blockReason(x, scope);
      if (reason) { blocked.push({ session_id: id, reason }); continue; }
      const objects = objectsFor(f, scope, ctx.remoteRoot);
      items.push({ session_id: id, objects, bytes: objects.reduce((a, o) => a + o.bytes, 0), fingerprint: fingerprint(f, scope, id) });
      // 风险由后端计算: 删除原始数据 (板端副本或本机 raw/) 时按归档与质检状态加重确认.
      const raw = scope === "robot" || (scope === "local" && !!f.raw);
      if (scope === "robot" && x.localState !== "present") risk.NO_LOCAL_COPY.push(id);
      if (raw && !x.archived && !x.legacy) risk.NOT_ARCHIVED.push(id);
      if (raw && !x.qcLatest && !x.legacy && x.eff !== "incomplete") risk.NOT_INSPECTED.push(id);
      if (scope === "robot" && x.eff === "incomplete") risk.INCOMPLETE_NOT_FORENSIC.push(id);
    }
  }

  const risks = [];
  if (risk.NO_LOCAL_COPY.length) risks.push({ code: "NO_LOCAL_COPY", level: "danger", requires_ack: true, session_ids: risk.NO_LOCAL_COPY, message: "本机没有副本: 删除板端副本后, 系统内将不再有这些录制", ack: "我已知晓这是该录制唯一的副本" });
  if (risk.NOT_ARCHIVED.length) risks.push({ code: "NOT_ARCHIVED", level: "warn", requires_ack: true, session_ids: risk.NOT_ARCHIVED, message: "尚未标记已归档 (推荐顺序: 回传 → 质检 → 归档 → 清理)", ack: "我确认在归档前删除" });
  if (risk.NOT_INSPECTED.length) risks.push({ code: "NOT_INSPECTED", level: "warn", requires_ack: true, session_ids: risk.NOT_INSPECTED, message: "尚未完成回放质检", ack: "我确认在质检前删除" });
  if (risk.INCOMPLETE_NOT_FORENSIC.length) risks.push({ code: "INCOMPLETE_NOT_FORENSIC", level: "danger", requires_ack: true, session_ids: risk.INCOMPLETE_NOT_FORENSIC, message: "保存不完整 (incomplete) 的录制", ack: "已取证或确认废弃" });
  risks.push({ code: "PERMANENT_DELETE", level: "info", requires_ack: false, session_ids: [], message: PERMANENT });

  const plan = {
    plan_id: `plan_${++state.planSeq}`, scope, scope_label: SCOPES[scope].label, target_location: SCOPES[scope].location,
    remote_root: ctx.remoteRoot, robot_host: ctx.robotHost,
    created_at: state.now(), expires_at: state.now() + PLAN_TTL_MS,
    items: items.map((i) => ({ ...i, bytes_text: fmtBytes(i.bytes), objects: i.objects.map((o) => ({ ...o, bytes_text: fmtBytes(o.bytes) })) })),
    blocked, risks,
    total_bytes: items.reduce((a, i) => a + i.bytes, 0),
  };
  plan.total_text = fmtBytes(plan.total_bytes);
  state.plans[plan.plan_id] = plan;
  return { plan };
}

/** 第三步前的执行校验: 计划存在且未过期, 必选风险全部勾选, 输入"删除". */
export function checkExecute(state, planId, ack, confirmText) {
  const plan = state.plans[planId];
  if (!plan) return { code: "PLAN_NOT_FOUND", object: "清理计划", problem: "计划不存在或已执行", next_step: "请重新发起清理" };
  if (state.now() > plan.expires_at) return { code: "DATA_CHANGED", object: "清理计划", problem: "计划已超过 10 分钟有效期", next_step: "数据已变化, 请刷新列表核对后重新发起清理" };
  if (confirmText !== "删除") return { code: "CONFIRM_TEXT", object: "确认输入", problem: "未输入\"删除\"", next_step: "在输入框中输入\"删除\"两字" };
  const missing = plan.risks.filter((r) => r.requires_ack && !ack.includes(r.code));
  if (missing.length) return { code: "RISK_NOT_ACKED", object: "风险确认", problem: `还有 ${missing.length} 项风险未勾选`, next_step: "逐项勾选风险确认" };
  if (!plan.items.length) return { code: "NOTHING_TO_DELETE", object: "清理计划", problem: "没有可执行的清理项", next_step: "关闭后核对被拒原因" };
  for (const item of plan.items) {
    const error = executionBlock(state, plan, item);
    if (error) return error;
  }
  return null;
}

function executionBlock(state, plan, item, jobId = null) {
  const ctx = currentContext(state, jobId);
  const src = state.facts.find((f) => f.id === (item.source_session_id || item.session_id));
  const reason = !src ? "录制不存在" : plan.scope === "robot" && (plan.remote_root !== ctx.remoteRoot || plan.robot_host !== ctx.robotHost) ? "板端来源配置已变化" : blockReason(facts(src, ctx), plan.scope);
  return reason ? { code: "CLEANUP_BLOCKED", object: item.session_id, problem: reason, next_step: "解除占用或状态限制后重新生成清理计划" } : null;
}

/** 持锁执行单项: 复核指纹 (文件变化则拒绝该项, DATA_CHANGED), 然后删除. 已删除项不回滚. */
export function runCleanupItem(state, plan, id, jobId = null) {
  const item = plan.items.find((i) => i.session_id === id);
  if (!item) return { error: { code: "PLAN_NOT_FOUND", object: id, problem: "该项不在清理计划中", next_step: "重新生成计划" } };
  const error = executionBlock(state, plan, item, jobId);
  if (error) return { error };
  const src = state.facts.find((f) => f.id === (item.source_session_id || id));
  const changed = !src || fingerprint(src, plan.scope, id) !== item.fingerprint || state.demo.dataChangedNext;
  if (changed) {
    state.demo.dataChangedNext = false;
    return { error: { code: "DATA_CHANGED", object: id, problem: "计划生成后文件发生变化, 已拒绝删除该项", next_step: "数据已变化, 请刷新列表核对" } };
  }
  const now = state.now();
  const scope = plan.scope;
  if (scope === "robot") {
    src.robot = null;
    state.storage.robotFree += src.bytes;
  } else if (scope === "cache") {
    src.replayPlan = { ...src.replay };
    src.replay = null; src.replayFile = null;
    state.storage.localFree += item.bytes;
  } else if (scope === "local") {
    if (src.transfer?.status === "complete") src.events.push({ kind: "transfer", at: src.transfer.completed_at, text: "回传完成 · 下载时已校验 (传输记录已随本机清理删除)" });
    if (src.replay) src.replayPlan = { ...src.replay };
    src.raw = null; src.incoming = null; src.replay = null; src.replayFile = null; src.transfer = null;
    state.storage.localFree += item.bytes;
  } else if (scope === "processed") {
    src.derived = src.derived.filter((d) => d.id !== id);
    state.storage.localFree += item.bytes;
  }
  src.events.push({ kind: "cleanup", scope, at: now, text: `${SCOPES[scope].label}${scope === "processed" ? ` ${id}` : ""} · 释放 ${fmtBytes(item.bytes)}` });
  return { ok: true };
}
