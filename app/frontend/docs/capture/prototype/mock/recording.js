import { DEVICES, RESTORE_NOTE, T } from "./config.js";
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
  state.rec.stoppedAt = null;
  state.segmentActive = true;
  const seq = state.batch.segments.length + 1;
  const seg = state.seg = { seq, trial: seq === 1, followed: state.teleop === "following", marks: [], startedAt: now(), origin: who };
  const timeout = state.demo.startTimeout;
  const result = timeout ? state.demo.startResult : "recording";
  state.demo.startTimeout = false;
  state.boardRecording = { state: "starting", startedAt: seg.startedAt, sessionId: null };
  log(state, who, "开始录制");
  if (state.teleop === "standby") {
    log(state, "系统", "尚未跟随, 当前录到的是站姿静止数据, 请尽快开始跟随", "warn");
  }
  // 板端可能已执行, 即使开录确认丢失也保留独立事实供后续刷新核对.
  later(T.startConfirm, () => {
    if (state.seg !== seg) return;
    state.boardRecording = {
      state: result, startedAt: result === "idle" ? 0 : seg.startedAt,
      sessionId: result === "recording" ? sessionId(seg.startedAt) : null,
    };
    if (!timeout && state.robotLink) confirmRecording(state);
  });
  later(T.resultUnknown, () => {
    if (state.seg !== seg || state.rec.wasRecording || state.rec.state === "saving") return;
    state.resultUnknown = true;
    log(state, "系统", "开录请求 45 秒无结果, 结果未知: 请穿戴者保持站稳, 不要重试开录; 请点击「刷新状态」确认板端状态, 或直接复原", "warn");
  });
}
export function confirmRecording(state) {
  state.rec.state = "recording";
  state.rec.startedAt = state.boardRecording.startedAt;
  state.rec.sessionId = state.boardRecording.sessionId;
  state.rec.wasRecording = true;
  state.resultUnknown = false;
}

export function refreshRecording(state) {
  if (!state.robotLink) {
    log(state, "系统", "无法读取板端录制状态, 请检查机器人连接后重新刷新", "warn");
    return { error: "无法读取板端录制状态, 请检查机器人连接", code: "RECORD_UNKNOWN" };
  }
  if (!state.resultUnknown) return { ok: true };
  if (state.boardRecording.state === "recording" && state.seg) {
    confirmRecording(state);
    log(state, "系统", "刷新状态: 已确认开始录制", "ok");
    return { ok: true };
  }
  if (state.boardRecording.state === "idle") {
    Object.assign(state.rec, { state: "idle", startedAt: 0, stoppedAt: null, frozenAt: 0, wasRecording: false, sessionId: null });
    state.seg = null;
    state.segmentActive = false;
    state.resultUnknown = false;
    log(state, "系统", "刷新状态: 已确认板端空闲, 已清理未确认的开录请求; 下一段请先复原再跟随", "ok");
    return { ok: true };
  }
  log(state, "系统", "板端尚未给出最终开录状态, 请保持站稳并稍后刷新", "warn");
  return { error: "开录结果仍未知, 请稍后刷新状态", code: "RESULT_UNKNOWN" };
}

export function doFollow(state, who) {
  const again = state.teleop === "hold";
  state.teleop = "following";
  state.segmentActive = true;
  state.followAt = now();
  if (state.seg && recordingLike(state)) {
    state.seg.followed = true;
  }
  log(state, who, `${again ? "重新跟随" : "开始跟随"} (过渡约 2 s, 请保持站稳)`);
}
export function doRestore(state, later, who, then) {
  state.teleop = "restoring";
  log(state, who, `复原 — 正在回到站姿 (${RESTORE_NOTE})`);
  later(T.transition, () => {
    if (state.teleop !== "restoring") return;
    state.teleop = "standby";
    if (!state.seg && !state.review) state.segmentActive = false;
    log(state, "系统", "目标已回站姿", "ok");
    then && then();
  });
}
export function doStop(state, later, who) {
  const seg = state.seg;
  if (!seg || state.rec.state === "saving") return;
  state.rec.stoppedAt = now();
  const duration = (state.rec.stoppedAt - state.rec.startedAt) / 1000;
  state.boardRecording.state = "saving";
  state.rec.state = "saving";
  state.rec.wasRecording = false;
  log(state, who, "停止并保存");
  if (state.teleop !== "standby" && state.teleop !== "restoring") {
    log(state, "系统", "正在等待保存结果; 停止录制不会停止跟随, 无需等待保存结果, 可直接复原");
  } else {
    log(state, "系统", "正在等待最终保存结果, 期间锁定开始录制和更换设备");
  }
  const result = state.demo.nextResult;
  state.demo.nextResult = "saved";
  later(T.saving, () => {
    if (state.seg !== seg) return;
    state.boardRecording = { state: "idle", startedAt: 0, sessionId: null };
    state.rec.state = "idle";
    state.review = {
      seq: seg.seq, trial: seg.trial, sessionId: state.rec.sessionId,
      path: `/home/rp/recordings/${state.rec.sessionId}`,
      duration,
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
    if (state.teleop === "following" || state.teleop === "hold") {
      log(state, "系统", "本段已保存, 机器人仍在跟随, 建议先复原再进入验收 (下一段从站姿开始)", "warn");
    } else if (state.teleop === "restoring") {
      log(state, "系统", "本段已保存, 机器人正在复原中…");
    }
    diskCheck(state); // 每段保存后检查一次磁盘空间
  });
}
