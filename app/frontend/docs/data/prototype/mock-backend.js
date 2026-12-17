import { scopeOptions } from "./mock/cleanup.js";
import { finishRecording, runCommand } from "./mock/commands.js";
import { detailView } from "./mock/detail.js";
import { sheetCsv } from "./mock/export.js";
import { newRecordingFact } from "./mock/fixtures.js";
import { fmtBytes, toGB } from "./mock/format.js";
import { interruptAll, tickJobs } from "./mock/jobs.js";
import { PRESETS, applyPreset, initialState } from "./mock/presets.js";
import { qcView } from "./mock/qc.js";
import { batchRedoCount, currentContext } from "./mock/context.js";
import { countTodo, filterRows, summarize } from "./mock/summary.js";

// 模拟数据模块后端 (B4 数据侧 / B7 / B8 / B9 / B10) 的 REST 查询, 写命令与 WS 推送.
// 页面只调用这里的接口 (相当于 /api/v1/recordings*, /jobs*, /cleanup*, /exports/*), 不读内部状态.
const TICK_MS = 200;
const LATENCY_MS = 160;
const SEGMENT_GB = 0.6; // "约可再录段数"按每段 0.6 GB 估算 (采集模块 DiskUsage 同口径)
const LOW_RATIO = 0.2;

export function createMockBackend() {
  let state = initialState();
  const listeners = new Set();
  let rev = 0;

  const ctx = () => currentContext(state);
  const emit = () => { rev += 1; for (const fn of listeners) fn(); };
  const env = { state: null, ctx };
  const delay = (v) => new Promise((resolve) => setTimeout(() => resolve(v), LATENCY_MS));

  setInterval(() => {
    const busy = tickJobs(state, TICK_MS / 1000);
    if (busy || state.live.state !== "idle") emit();
  }, TICK_MS);

  function rowsAll(c = ctx()) {
    return state.facts.map((f) => summarize(f, c)).sort((a, b) => b.started_at - a.started_at);
  }

  function storageView() {
    const side = (free, total, online) => {
      const ratio = free / total;
      return { online, free_text: `${Math.round(toGB(free))} GB`, ratio, pct: Math.round(ratio * 100), segments: Math.floor(toGB(free) / SEGMENT_GB), low: online && ratio < LOW_RATIO };
    };
    return { local: side(state.storage.localFree, state.storage.localTotal, true), robot: side(state.storage.robotFree, state.storage.robotTotal, state.robotOnline) };
  }

  /** GET /api/v1/recordings → RecordingListView. */
  function list(p) {
    const c = ctx();
    const all = rowsAll(c);
    const scoped = filterRows(all, { ...p, tab: "all", subfilter: null });
    return {
      rows: filterRows(all, p),
      counts: countTodo(all),
      tab_counts: { pending: filterRows(scoped, { tab: "pending" }).length, all: scoped.length, abnormal: filterRows(scoped, { tab: "abnormal" }).length },
      storage: storageView(),
      batches: Object.values(state.batches).filter((b) => !b.imported).map((b) => ({ id: b.id, name: b.name, task: b.task, trial: b.trial, redo: batchRedoCount(state, b.id) })),
      robot_online: state.robotOnline,
      recording_gate: { active: state.live.state !== "idle" && !state.allowDuringRecording, state: state.live.state },
      read_only: state.readOnly,
      mock_mode: state.mockMode,
      notices: state.notices,
      last_operator: state.lastOperator, // 质检人 / 归档人默认填入上次输入值
      library_rev: rev,
    };
  }

  function command(name, args) {
    env.state = state;
    const res = runCommand(env, name, args);
    emit();
    return delay(res);
  }

  // ---------- 演示: 采集页录制 ----------
  function startRecording() {
    if (state.live.state !== "idle") return;
    const batch = state.batches.b_1214_pm;
    const seqInBatch = state.facts.filter((f) => f.sheet?.batchId === batch.id).length + 1;
    const f = newRecordingFact(state.now(), { ego: true, task: batch.task, batchId: batch.id, seqInBatch });
    state.facts.push(f);
    state.live = { state: "recording", sessionId: f.id };
    emit();
  }
  function stopRecording() {
    if (state.live.state !== "recording") return;
    state.live.state = "saving";
    emit();
    setTimeout(() => {
      const f = state.facts.find((r) => r.id === state.live.sessionId);
      if (f) finishRecording(state, f, Math.max(3, (state.now() - f.startMs) / 1000));
      state.live = { state: "idle", sessionId: null };
      emit();
    }, 1500);
  }
  function acceptLatest() {
    const f = [...state.facts].reverse().find((r) => r.sheet?.status === "pending_accept" && r.session.closed_time_ns);
    if (!f) return false;
    f.sheet.status = "accepted";
    f.sheet.acceptances.push({ revision: 1, outcome: "成功", wearer: state.batches[f.sheet.batchId].wearer, device: state.batches[f.sheet.batchId].device, note: "", at: state.now() });
    emit();
    return true;
  }

  return {
    list,
    /** GET /api/v1/recordings/{id} */
    detail: (id) => { const f = state.facts.find((r) => r.id === id); return f ? detailView(f, ctx()) : null; },
    /** GET /api/v1/recordings/{id}/qc */
    qc: (id) => { const f = state.facts.find((r) => r.id === id); return f ? qcView(f, ctx(), state) : null; },
    /** 清理第一步的范围可用性 (计划生成前的预览). */
    cleanupScopes: (targets, derivedIds) => scopeOptions(state, ctx(), targets, derivedIds),
    /** GET /api/v1/jobs/{id} */
    job: (id) => state.jobs.find((j) => j.id === id) || null,
    plan: (id) => state.plans[id] || null,
    /** GET /api/v1/exports/sheet.csv (当前筛选范围) */
    exportCsv: (p) => sheetCsv(state, ctx(), filterRows(rowsAll(), p).map((r) => r.session_id)),
    fmtBytes,
    command,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    presets: PRESETS,
    reset(id = "default") {
      state = initialState();
      const route = applyPreset(state, id, { startRecording });
      emit();
      return route;
    },
    demo: {
      get: () => ({ robotOnline: state.robotOnline, live: state.live.state, readOnly: state.readOnly, mockMode: state.mockMode, lowSpace: storageView().local.low || storageView().robot.low, ...state.demo }),
      set(key, value) {
        if (key === "robotOnline") state.robotOnline = value;
        else if (key === "readOnly") state.readOnly = value;
        else if (key === "mockMode") state.mockMode = value;
        else if (key === "lowSpace") {
          state.storage.localFree = (value ? 41 : 186) * 1024 ** 3;
          state.storage.robotFree = (value ? 9 : 64) * 1024 ** 3;
        } else state.demo[key] = value;
        emit();
      },
      startRecording, stopRecording, acceptLatest,
      restartBackend() { interruptAll(state); state.viewers.clear(); emit(); },
    },
  };
}
