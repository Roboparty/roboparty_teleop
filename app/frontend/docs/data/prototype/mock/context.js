// 每次调用读取当前环境和任务锁。清理任务复核时仅排除自身。
import { activeJobIndex } from "./rules.js";

export function currentContext(state, excludeJobId = null) {
  return {
    batches: state.batches, redoRequests: state.redoRequests,
    robotOnline: state.robotOnline, robotHost: state.robotHost, remoteRoot: state.remoteRoot,
    replayOptions: state.replayOptions, live: state.live,
    jobs: activeJobIndex(state.jobs.filter((j) => j.id !== excludeJobId)),
    viewers: state.viewers, allowDuringRecording: state.allowDuringRecording, now: state.now(),
  };
}

export function batchRedoCount(state, batchId) {
  const ids = new Set(state.facts.filter((f) => f.sheet?.batchId === batchId && f.sheet.status === "redo").map((f) => f.id));
  for (const request of Object.values(state.redoRequests)) if (request.batch_id === batchId) ids.add(request.session_id);
  return ids.size;
}
