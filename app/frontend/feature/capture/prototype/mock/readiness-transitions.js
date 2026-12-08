import { allPass } from "./readiness.js";
import { log } from "./state.js";
import { diskCheck } from "./tasks.js";
import { batchName } from "./time.js";

// 进入页面 (或上一批次结束) 即建一个草稿批次, 任务为空: 准备清单第 1 步为它绑定任务.
export function ensureBatch(state) {
  if (state.batch) return false;
  state.batch = { name: batchName(), task: null, taskId: null, trial: false, target: null, state: "draft", wearer: state.lastWearer, segments: [] };
  log(state, "系统", `自动创建批次 ${state.batch.name} (草稿), 请在任务栏为本批次选择任务`);
  return true;
}

// 进入就绪 (未就绪 → 就绪, 且不在一段之中) 时检查一次磁盘空间.
export function watchReady(state) {
  const ready = allPass(state);
  const idle = state.rec.state === "idle" && !state.review && state.teleop === "standby";
  if (ready && !state.wasReady && idle) diskCheck(state);
  state.wasReady = ready;
}

export function resetChecks(state, reason) {
  state.calibrated = false;
  state.previewOk = false;
  if (reason) log(state, "系统", reason, "warn");
}
