import { allPass } from "./readiness.js";
import { log } from "./state.js";
import { batchName } from "./time.js";

export function ensureBatch(state) {
  if (!state.batch && allPass(state) && state.rec.state === "idle") {
    state.batch = { name: batchName(), task: "teleop", target: 20, state: "draft", wearer: state.lastWearer, segments: [] };
    log(state, "系统", `已就绪, 自动创建批次 ${state.batch.name} (草稿)`);
    return true;
  }
  return false;
}

export function resetChecks(state, reason) {
  state.calibrated = false;
  state.previewOk = false;
  if (reason) log(state, "系统", reason, "warn");
}
