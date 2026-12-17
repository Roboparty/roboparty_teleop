// B9 长任务引擎 (后端文档 §5): 队列, 资源锁 (robot-ssh 并发 1), 录制闸门, 进度解析, 取消与续传, 批量父子汇总.
// 模拟时长已压缩: 回传约 140 MB/s, 回放生成约 3.5 s, 平滑约 3 s, 清理每段约 0.5 s.
import { replaySignature, makeReport, makeSmoothing, makeTransfer } from "./files.js";
import { fakeSha, mb } from "./format.js";
import { runCleanupItem } from "./cleanup.js";

const TERMINAL = new Set(["succeeded", "failed", "interrupted", "cancelled"]);
const SPEED = mb(140);

export function createJob(state, kind, sessionIds, options = {}) {
  const job = {
    id: `job_${++state.jobSeq}`, kind, state: "queued", options, createdAt: state.now(), finishedAt: null, batch: sessionIds.length > 1,
    items: sessionIds.map((sessionId) => ({ sessionId, state: "queued", phase: null, stageText: kind === "transfer" ? "排队中" : "排队中", progress: 0, t: 0, error: null })),
  };
  state.jobs.push(job);
  return job;
}

const fact = (state, id) => state.facts.find((f) => f.id === id);
const err = (object, problem, next_step) => ({ object, problem, next_step });

function finish(item, st, stageText, error = null) {
  item.state = st;
  item.stageText = stageText;
  item.error = error;
}

// ---------- transfer ----------
function stopTransfer(state, item, st, error) {
  const f = fact(state, item.sessionId);
  if (f && item.phase) {
    // SIGINT 保留 .incoming 暂存, 板端原文件不动; 回传记录写为 interrupted / failed.
    f.incoming = { bytes: Math.max(f.incoming?.bytes || 0, Math.round(item.progress * f.bytes)) };
    if (f.transfer) f.transfer.status = st === "failed" ? "failed" : "interrupted";
  }
  finish(item, st, st === "cancelled" ? "已取消" : st === "failed" ? "回传失败" : "回传中断", error);
}

function stepTransfer(state, job, item, dt, ssh) {
  const f = fact(state, item.sessionId);
  if (!f || !f.robot) return finish(item, "failed", "回传失败", err(item.sessionId, "板端已无该录制", "刷新列表核对"));
  const gate = state.live.state !== "idle" && !state.allowDuringRecording;
  if (item.state === "queued" || item.state === "waiting") {
    if (gate) { item.state = "waiting"; item.stageText = "等待录制结束"; return; }
    if (!state.robotOnline) { item.state = "waiting"; item.stageText = "等待机器人连接"; return; }
    if (ssh.busy) { item.state = "queued"; item.stageText = "排队中"; return; }
    ssh.busy = true;
    item.state = "running";
    item.phase = "hash";
    item.t = 0;
    item.progress = (f.incoming?.bytes || 0) / f.bytes;
    item.stageText = `传输中 ${Math.floor(item.progress * 100)}%`;
    f.transfer = makeTransfer(f.session, f.bytes, { status: "transferring", startedAt: state.now(), host: state.robotHost, remoteRoot: state.remoteRoot });
    f.incoming = f.incoming || { bytes: 0 };
    return;
  }
  ssh.busy = true;
  if (!state.robotOnline) return stopTransfer(state, item, "interrupted", err(item.sessionId, "传输中断: 未连接到机器人", "检查网络后点击\"继续\"续传"));
  item.t += dt;
  if (item.phase === "hash") {
    if (item.t >= 0.6) { item.phase = "copy"; item.t = 0; }
    return;
  }
  if (item.phase === "copy") {
    item.progress = Math.min(1, item.progress + (SPEED * dt) / f.bytes);
    f.incoming.bytes = Math.round(item.progress * f.bytes);
    item.stageText = `传输中 ${Math.floor(item.progress * 100)}%`;
    if (state.demo.failNextTransfer && item.progress >= 0.4) {
      state.demo.failNextTransfer = false;
      return stopTransfer(state, item, "failed", err(item.sessionId, "传输失败: 板端连接超时", "检查网络后点击\"继续\"续传, 已传部分保留"));
    }
    if (item.progress >= 1) { item.phase = "verify"; item.t = 0; item.stageText = "校验中"; }
    return;
  }
  if (item.phase === "verify" && item.t >= 1.2) {
    // 双次源端校验通过: 原子移入 raw/, 写 transfers/<id>.json.
    f.raw = { unreadable: false, parseError: null };
    f.incoming = null;
    f.transfer = makeTransfer(f.session, f.bytes, { status: "complete", startedAt: f.transfer.started_at, completedAt: state.now(), host: state.robotHost, remoteRoot: state.remoteRoot });
    state.storage.localFree -= f.bytes;
    finish(item, "succeeded", "完成");
    item.progress = 1;
  }
}

// ---------- replay_build ----------
function stepReplay(state, job, item, dt) {
  const f = fact(state, item.sessionId);
  if (!f?.raw) return finish(item, "failed", "生成失败", err(item.sessionId, "本机无原始数据", "请先回传"));
  if (item.state !== "running") { item.state = "running"; item.t = 0; }
  item.t += dt;
  const total = Object.values(f.session.message_counts).reduce((a, b) => a + b, 0);
  item.progress = Math.min(1, item.t / 3.5);
  item.stageText = `正在生成离线回放缓存 · 已读取 ${Math.round(total * item.progress).toLocaleString("en-US")} 条消息`;
  if (item.progress >= 1) {
    const base = f.replayPlan || makeReport(f.session);
    // 在同一任务锁内替换失效缓存。仅模拟文件，真实后端须受控删除旧输出目录后重建。
    state.storage.localFree += f.replay?.rrd_bytes || 0;
    const hash = fakeSha(`rrd:${f.id}:${state.now()}:${JSON.stringify(state.replayOptions)}:${JSON.stringify(f.session)}:${JSON.stringify(f.sourceHashes)}`);
    f.replay = { ...base, signature: replaySignature(f.session, state.replayOptions, f.sourceHashes), rrd_sha256: hash, built_at: state.now() };
    f.replayFile = { bytes: f.replay.rrd_bytes, sha256: hash };
    delete state.qcDrafts[f.id];
    f.replayPlan = null;
    state.storage.localFree -= f.replay.rrd_bytes;
    finish(item, "succeeded", "完成");
  }
}

// ---------- smooth ----------
function stepSmooth(state, job, item, dt) {
  const f = fact(state, item.sessionId);
  if (!f?.raw) return finish(item, "failed", "平滑失败", err(item.sessionId, "本机无原始数据", "请先回传"));
  if (item.state !== "running") { item.state = "running"; item.t = 0; }
  item.t += dt;
  item.progress = Math.min(1, item.t / 3);
  item.stageText = `平滑处理中 ${Math.floor(item.progress * 100)}%`;
  if (item.progress >= 1) {
    const { sigma_ms: sigma, gap_ms: gap } = job.options;
    const bytes = Math.round(f.bytes * 0.18);
    f.derived.push({ id: `${f.id}_upper_gaussian${sigma}ms`, sigma, gap, bytes, createdAt: state.now(), report: makeSmoothing(f.id, { sigma, gap }) });
    state.storage.localFree -= bytes;
    finish(item, "succeeded", "完成");
  }
}

// ---------- cleanup (逐项, 不回滚) ----------
function stepCleanup(state, job, item, dt, ctx) {
  if (ctx.cleanupBusy.has(job.id)) return; // 同一计划逐段执行
  ctx.cleanupBusy.add(job.id);
  if (item.state !== "running") { item.state = "running"; item.t = 0; }
  item.t += dt;
  const done = job.items.filter((i) => TERMINAL.has(i.state)).length;
  item.stageText = `清理中 ${done + 1}/${job.items.length}`;
  if (item.t < 0.5) return;
  const res = runCleanupItem(state, job.options.plan, item.sessionId, job.id);
  if (res.error) finish(item, "failed", "失败", res.error);
  else finish(item, "succeeded", "已删除");
}

/** 推进全部任务一步; 返回是否有变化 (有进行中任务时总是 true). */
export function tickJobs(state, dt) {
  const ssh = { busy: state.jobs.some((j) => j.kind === "transfer" && j.items.some((i) => i.state === "running")) };
  const ctx = { cleanupBusy: new Set() };
  let changed = false;
  for (const job of state.jobs) {
    if (TERMINAL.has(job.state)) continue;
    changed = true;
    job.state = "running";
    for (const item of job.items) {
      if (TERMINAL.has(item.state)) continue;
      if (job.kind === "transfer") {
        if (item.state === "running") ssh.busy = false; // 释放自身占用后再判定, 保证同一项连续推进
        stepTransfer(state, job, item, dt, ssh);
      } else if (job.kind === "replay_build") stepReplay(state, job, item, dt);
      else if (job.kind === "smooth") stepSmooth(state, job, item, dt);
      else if (job.kind === "cleanup") stepCleanup(state, job, item, dt, ctx);
    }
    if (job.items.every((i) => TERMINAL.has(i.state))) finalize(state, job);
  }
  return changed;
}

function finalize(state, job) {
  const items = job.items;
  const ok = items.filter((i) => i.state === "succeeded").length;
  const bad = items.filter((i) => i.state === "failed" || i.state === "interrupted");
  job.state = bad.length ? (items.some((i) => i.state === "failed") ? "failed" : "interrupted") : ok ? "succeeded" : "cancelled";
  job.finishedAt = state.now();
  // event job_update: 批量回传与清理在数据页展示汇总条.
  if ((job.kind === "transfer" && job.batch) || job.kind === "cleanup") {
    state.notices.push({
      id: `n_${job.id}`, jobId: job.id, kind: job.kind, succeeded: ok,
      cancelled: items.filter((i) => i.state === "cancelled").length,
      failed: bad.map((i) => ({ sessionId: i.sessionId, reason: i.error ? `${i.error.problem}` : i.stageText, next: i.error?.next_step || "" })),
      skipped: job.options.skipped || [],
    });
  }
}

/** 取消: 运行中的回传发 SIGINT 转为中断 (保留暂存), 排队中直接取消; 回放生成与平滑终止并删除未完成输出. */
export function cancelItem(state, job, sessionId) {
  const item = job.items.find((i) => i.sessionId === sessionId && !TERMINAL.has(i.state));
  if (!item) return false;
  if (job.kind === "transfer") {
    if (item.state === "running") stopTransfer(state, item, "interrupted", err(sessionId, "已取消回传", "点击\"继续\"续传, 已传部分保留"));
    else finish(item, "cancelled", "已取消");
  } else if (job.kind === "cleanup") {
    return false; // 只能在段与段之间取消整个计划, 原型不提供
  } else finish(item, "cancelled", "已取消");
  if (job.items.every((i) => TERMINAL.has(i.state))) finalize(state, job);
  return true;
}

/** 后端重启: 残留的 running / queued / waiting 一律置为 interrupted. */
export function interruptAll(state) {
  for (const job of state.jobs) {
    if (TERMINAL.has(job.state)) continue;
    for (const item of job.items) {
      if (TERMINAL.has(item.state)) continue;
      if (job.kind === "transfer") stopTransfer(state, item, "interrupted", err(item.sessionId, "后端重启, 任务已中断", "点击\"继续\"续传"));
      else finish(item, "interrupted", "已中断", err(item.sessionId, "后端重启, 任务已中断", "重新发起"));
    }
    finalize(state, job);
  }
}
