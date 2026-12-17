import { guard } from "./guards.js";
import { inTransition, keysOf, recordingLike } from "./teleop-state.js";
import { clock } from "./time.js";

function primaryAction(state, cmd, label, extra = {}) {
  const g = guard(state, cmd);
  return {
    cmd, label, keys: keysOf(state, cmd),
    enabled: !g || !g.hard,
    reason: g && g.hard ? g.hard : null,
    processing: !!state.pending[cmd],
    ...extra,
  };
}
const busy = (label, reason) => ({ label, processing: true, enabled: false, keys: [], ...(reason ? { reason } : {}) });

// 单段采集流程的四个步骤: 跟随 → 开录 → 保存 → 复原 (5.8 步骤推导).
// 一段从"开始跟随"起算; 跟随先于开录, 复原晚于保存. 停录不会停止跟随, 所以保存期间 (甚至保存失败后) 复原都可用.
export function beatsView(state) {
  const r = state.rec.state;
  const seg = state.seg;
  const steps = [
    { n: 1, label: "跟随", state: "pending", meta: "" },
    { n: 2, label: "开录", state: "pending", meta: "" },
    { n: 3, label: "保存", state: "pending", meta: "" },
    { n: 4, label: "复原", state: "pending", meta: "" },
  ];
  let primary = null;
  let alt = null;
  let step = 1;
  let primaryFirst = false;

  const rv = state.review;
  const b = state.batch;
  if (b && b.trial && b.segments.length && !rv && r === "idle" && !state.pending.record_start) {
    // 体验批次只含一段, 已验收: 不回到下一段的"开始跟随", 主按钮为"结束体验" (打开结束批次向导).
    // 结束批次向导在验收后自动打开; 这里是关掉向导后的入口. 机器人仍在跟随时并排保留"直接复原".
    steps.forEach((st) => { st.state = "done"; st.meta = "完成"; });
    step = 4;
    primary = { cmd: "wizard_open", label: "结束体验", enabled: true, keys: [] };
    if (state.teleop !== "standby") {
      steps[3].state = state.teleop === "restoring" ? "processing" : "next";
      steps[3].meta = state.teleop === "restoring" ? "复原中…" : "";
      alt = state.teleop === "restoring" ? null : primaryAction(state, "restore", "直接复原");
    }
  } else if (rv && !rv.opened) {
    // 已保存, 尚未进入验收: 不自动跳转. 机器人仍在跟随时, 复原 (提醒色) 与进入验收并排, 由操作员决定;
    // 已回站姿时只剩"进入验收".
    steps[0].state = "done"; steps[0].meta = "完成";
    steps[1].state = "done"; steps[1].meta = "完成";
    steps[2].state = "done"; steps[2].meta = rv.result === "incomplete" ? "保存不完整" : rv.missingTopics.length ? "已保存 · 缺失话题" : "已保存";
    const review = { cmd: "open_review", label: "进入验收", enabled: true, keys: [] };
    if (state.teleop === "standby") {
      step = 4;
      steps[3].state = "done"; steps[3].meta = "完成";
      primary = review;
    } else {
      step = 4;
      if (state.teleop === "restoring") { steps[3].state = "processing"; steps[3].meta = "复原中…"; }
      else steps[3].state = "next";
      primary = state.teleop === "restoring"
        ? { ...busy("复原中…", "复原过渡中 (约 2 s)"), cmd: "restore", tone: "warn" }
        : primaryAction(state, "restore", "复原", { tone: "warn" });
      alt = review;
      primaryFirst = true; // 复原 在左, 进入验收 在右
      steps[3].tone = "warn";
    }
  } else if (!rv && !seg && r === "idle" && !state.segmentActive && state.teleop !== "standby") {
    // 验收不要求先复原, 但下一段不能继承上一段的跟随.
    step = 4;
    steps[3].state = state.teleop === "restoring" ? "processing" : "next";
    steps[3].meta = state.teleop === "restoring" ? "复原中…" : "下一段开始前请先复原";
    primary = state.teleop === "restoring"
      ? busy("复原中…", "请等待目标回到站姿")
      : primaryAction(state, "restore", "复原", { tone: "warn" });
  } else if (r === "saving") {
    // 保存中: 第 3 步处理中; 机器人仍在跟随时, 第 4 步 (复原) 可以同时进行.
    step = 3;
    steps[0].state = "done"; steps[0].meta = "完成";
    steps[1].state = "done"; steps[1].meta = seg ? `完成 · ${clock(seg.startedAt)}` : "完成";
    steps[2].state = "processing"; steps[2].meta = "保存中…";
    if (state.teleop === "restoring") {
      steps[3].state = "processing"; steps[3].meta = "复原中…";
      primary = busy("复原中…", "复原过渡中 (约 2 s)");
    } else if (state.teleop === "standby") {
      steps[3].state = "done"; steps[3].meta = "完成";
      primary = busy("保存中…");
    } else {
      step = 4;
      steps[3].state = "next";
      primary = primaryAction(state, "restore", "复原", { tone: "warn" });
    }
  } else if (state.orphan) {
    step = 3;
    steps[1].state = "active";
    primary = primaryAction(state, "stop_save", "处理板端录制", { tone: "warn" });
  } else if (r === "starting" || state.pending.record_start) {
    // 开录请求处理中: 跟随已完成, 第 2 步处理中.
    step = 2;
    steps[0].state = "done"; steps[0].meta = "完成";
    steps[1].state = "processing"; steps[1].meta = "开始中…";
    primary = busy("开始中…");
    // 开录结果未知时机器人已在跟随, 复原 (放弃本段) 不依赖录制状态, 始终保留入口.
    if (state.teleop !== "standby" && state.teleop !== "restoring") alt = primaryAction(state, "restore", "直接复原");
  } else if (recordingLike(state) && seg) {
    steps[1].state = "done"; steps[1].meta = `完成 · ${clock(seg.startedAt)}`;
    if (state.teleop === "standby" && !seg.followed) {
      // 违序开录 (软限制已确认): 当前录的是站姿静止数据, 提醒已写入"最近操作".
      step = 1;
      steps[0].state = "next"; steps[0].meta = "录制中 · 尚未跟随";
      primary = primaryAction(state, "follow", "开始跟随");
      alt = primaryAction(state, "stop_save", "停止并保存");
    } else if (state.teleop === "following" && inTransition(state)) {
      step = 1;
      steps[0].state = "processing"; steps[0].meta = "过渡中 · 请保持站稳";
      primary = busy("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳");
    } else if (state.teleop === "hold") {
      step = 1;
      steps[0].state = "active"; steps[0].meta = "已中断 · 需重新跟随";
      primary = primaryAction(state, "follow", "重新跟随");
      alt = primaryAction(state, "stop_save", "停止并保存");
    } else {
      // 跟随 (或意外已复原, 如设备按了复原) 且仍在录制: 执行任务, 下一步是保存.
      step = 3;
      steps[0].state = "done"; steps[0].meta = "完成";
      steps[1].state = "active"; steps[1].meta = state.teleop === "standby" ? "录制中 · 已回站姿" : "录制中 · 执行任务";
      steps[2].state = "next";
      if (state.teleop === "restoring") { steps[3].state = "processing"; steps[3].meta = "复原中…"; }
      primary = primaryAction(state, "stop_save", "停止并保存");
    }
    if (state.rec.state === "unknown") {
      // 录制中状态未知: 保持当前步骤, 变灰; 停止入口保持可用 (5.8 步骤推导).
      primary = primaryAction(state, "stop_save", "停止并保存");
      alt = null;
    }
  } else if (state.teleop === "restoring") {
    // 开录前取消跟随: 复原中.
    steps[0].state = "processing"; steps[0].meta = "复原中…";
    primary = busy("复原中…", "复原过渡中 (约 2 s)");
  } else if (state.teleop === "hold") {
    steps[0].state = "active"; steps[0].meta = "已中断 · 需重新跟随";
    primary = primaryAction(state, "follow", "重新跟随");
    alt = primaryAction(state, "restore", "直接复原");
  } else if (state.teleop === "following") {
    steps[0].state = "done"; steps[0].meta = "完成";
    if (inTransition(state)) {
      steps[0].state = "processing"; steps[0].meta = "过渡中 · 请保持站稳";
      primary = busy("过渡中", "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳");
    } else {
      step = 2;
      steps[1].state = "next";
      primary = primaryAction(state, "record_start", "开始录制");
      alt = primaryAction(state, "restore", "直接复原");
    }
  } else {
    steps[0].state = "next";
    primary = primaryAction(state, "follow", "开始跟随");
  }
  return { step, steps, primary, alt, primaryFirst };
}
