import { DEVICES, T } from "./config.js";
import { log } from "./state.js";
import { diskCheck } from "./tasks.js";
import { recordingLike } from "./teleop-state.js";
import { mmss, now, sessionId } from "./time.js";

// 保存结果异常的说明 (段验收用其判断异常形态; 原因与建议只写入"最近操作", 卡内不重复).
export function saveIssue(result, missingTopics) {
  if (result === "incomplete") return { title: "保存不完整", reason: "写盘时 EGO 视频流中断, counts_final 为 false.", advice: "数据保留在板端, 默认不直接使用. 检查 EGO 连接与磁盘空间后, 建议标记需重采." };
  if (missingTopics.length) return { title: "缺失话题", reason: `已保存, 但缺少 ${missingTopics.join(", ")}.`, advice: "检查推理是否开始, 发布许可是否开启, 输入与 DDS. 该段通常需要重采." };
  return null;
}

export function beginStarting(state, later, who) {
  state.rec.state = "starting";
  const seq = state.batch.segments.length + 1;
  state.seg = { seq, trial: seq === 1, followed: state.teleop === "following", marks: [], startedAt: now(), origin: who };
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
    state.seg.followed = true;
  }
  log(state, who, again ? "重新跟随" : "开始跟随");
}
export function doRestore(state, later, who, then) {
  state.teleop = "restoring";
  log(state, who, "复原");
  later(T.transition, () => {
    if (state.teleop !== "restoring") return;
    state.teleop = "standby";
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
      marks: seg.marks.map((m) => ({ tag: m.tag, at: mmss(m.at), note: m.note })), // 录制内时刻统一为 分:秒, 与录制时长, 最近操作一致
      origin: seg.origin,
      opened: false, // 保存后不自动跳转: 由操作员选择复原或进入验收
    };
    state.seg = null;
    state.rec.sessionId = null;
    const issue = saveIssue(state.review.result, state.review.missingTopics);
    log(state, "系统", issue ? `${issue.title}: ${issue.reason} ${issue.advice}` : "录制已保存", issue ? "error" : "ok");
    diskCheck(state); // 每段保存后检查一次磁盘空间
  });
}
