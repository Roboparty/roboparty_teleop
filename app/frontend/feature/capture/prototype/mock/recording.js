import { DEVICES, T } from "./config.js";
import { log } from "./state.js";
import { elapsed, recordingLike } from "./teleop-state.js";
import { mmss, now, sessionId } from "./time.js";

export function beginStarting(state, later, who) {
  state.rec.state = "starting";
  const seq = state.batch.segments.length + 1;
  state.seg = { seq, trial: seq === 1, followed: false, restored: false, marks: [], startedAt: now(), origin: who };
  log(state, who, "开始录制");
  if (state.demo.startTimeout) {
    state.demo.startTimeout = false;
    const startedAt = now();
    later(T.resultUnknown, () => {
      if (state.rec.state !== "starting") return;
      state.resultUnknown = true;
      state.seg.startedAt = startedAt;
      log(state, "系统", "开录请求 45 秒无结果, 结果未知", "warn");
    });
    return;
  }
  later(T.startConfirm, () => {
    if (state.rec.state !== "starting") return;
    confirmRecording(state);
  });
}
export function confirmRecording(state) {
  state.rec.state = "recording";
  state.rec.startedAt = state.seg.startedAt;
  state.rec.sessionId = sessionId(state.seg.startedAt);
  state.rec.wasRecording = true;
  state.resultUnknown = false;
}

export function doFollow(state, who) {
  const again = state.teleop === "hold";
  state.teleop = "following";
  state.followAt = now();
  if (state.seg && recordingLike(state)) {
    if (!state.seg.followed) state.seg.followedAtSec = elapsed(state);
    state.seg.followed = true;
    state.seg.restored = false;
  }
  log(state, who, again ? "重新跟随" : "开始跟随");
}
export function doRestore(state, later, who, then) {
  state.teleop = "restoring";
  log(state, who, "复原");
  later(T.transition, () => {
    if (state.teleop !== "restoring") return;
    state.teleop = "standby";
    if (state.seg && state.seg.followed) state.seg.restored = true;
    then && then();
  });
}
export function doStop(state, later, who) {
  state.rec.state = "saving";
  state.rec.wasRecording = false;
  log(state, who, "停止并保存");
  const result = state.demo.nextResult;
  state.demo.nextResult = "saved";
  later(T.saving, () => {
    const seg = state.seg;
    const dur = (now() - state.rec.startedAt) / 1000;
    state.rec.state = "idle";
    state.review = {
      seq: seg.seq, trial: seg.trial, sessionId: state.rec.sessionId,
      path: `/home/rp/recordings/${state.rec.sessionId}`,
      duration: dur,
      result: result === "incomplete" ? "incomplete" : "saved",
      countsFinal: result !== "incomplete",
      missingTopics: result === "missing" ? ["/dexhand_right/cmd"] : [],
      device: state.device ? DEVICES[state.device] : "—",
      batch: state.batch.name, task: state.batch.task,
      marks: seg.marks.map((m) => ({ tag: m.tag, at: mmss(m.at), note: m.note })),
      origin: seg.origin,
    };
    state.seg = null;
    state.rec.sessionId = null;
    log(state, "系统", result === "incomplete" ? "录制保存不完整" : result === "missing" ? "已保存, 但有缺失话题" : "录制已保存", result === "incomplete" ? "error" : result === "missing" ? "warn" : "ok");
  });
}
