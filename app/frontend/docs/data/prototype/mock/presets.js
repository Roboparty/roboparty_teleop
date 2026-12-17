// 演示场景 (?scene=<id>). 每个场景从同一组 fixture 出发, 只改动外部条件或数据.
import { REMOTE_ROOT, REPLAY_OPTIONS, ROBOT_HOST } from "./files.js";
import { BATCHES, initialFacts } from "./fixtures.js";

const GB = 1024 ** 3;

export function initialState() {
  return {
    facts: initialFacts(),
    batches: structuredClone(BATCHES),
    robotOnline: true,
    robotHost: ROBOT_HOST, remoteRoot: REMOTE_ROOT, replayOptions: { ...REPLAY_OPTIONS },
    redoRequests: {},
    live: { state: "idle", sessionId: null },
    allowDuringRecording: false,
    readOnly: false,
    mockMode: false,
    storage: { localFree: 186 * GB, localTotal: 320 * GB, robotFree: 64 * GB, robotTotal: 233 * GB },
    jobs: [], jobSeq: 0,
    plans: {}, planSeq: 0,
    notices: [],
    viewers: new Map(), viewerSeq: 0,
    qcDrafts: {}, replayFailures: {},
    lastOperator: "",
    demo: { failNextTransfer: false, replayEnvMissing: false, seekSupported: false, dataChangedNext: false, viewerExited: false },
    now: () => Date.now(),
  };
}

export const PRESETS = [
  { id: "default", label: "典型数据 (覆盖全部状态)" },
  { id: "offline", label: "板端离线" },
  { id: "recording", label: "采集页正在录制" },
  { id: "readonly", label: "只读观看 (另一窗口持有操作权)" },
  { id: "lowspace", label: "存储空间偏低" },
  { id: "batch", label: "采集页结束批次 → 去回传" },
  { id: "empty", label: "待办全部处理完" },
];

/** 场景对页面路由的建议 (例如从采集页"去回传"带入批次筛选). */
export function applyPreset(state, id, { startRecording }) {
  switch (id) {
    case "offline": state.robotOnline = false; return null;
    case "recording": startRecording(); return null;
    case "readonly": state.readOnly = true; return null;
    case "lowspace": state.storage.localFree = 41 * GB; state.storage.robotFree = 9 * GB; return null;
    case "batch": return { tab: "pending", batch: state.batches.b_1214_pm.name };
    case "empty":
      // 全部数据已质检合格, 已归档并清理副本: 待办清零, "全部"中仍可回溯.
      state.facts = state.facts.filter((f) => f.qc.some((q) => q.conclusion === "passed"));
      for (const f of state.facts) {
        f.archive = f.archive || { operator: "赵质检", location: "NAS /team/rp1", at: f.qc[0].at + 10 * 60e3 };
        if (f.robot || f.raw) f.events.push({ kind: "cleanup", scope: f.raw ? "local" : "robot", at: f.archive.at + 5 * 60e3, text: "删除副本" });
        f.robot = null; f.raw = null; f.replay = null; f.replayFile = null; f.transfer = null; f.derived = [];
      }
      return null;
    default: return null;
  }
}
