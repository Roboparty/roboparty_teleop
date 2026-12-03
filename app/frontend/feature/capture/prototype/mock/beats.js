import { guard } from "./guards.js";
import { inTransition, keysOf, recordingLike } from "./teleop-state.js";
import { clock, mmss } from "./time.js";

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

export function beatsView(state) {
  const r = state.rec.state;
  const seg = state.seg;
  const steps = [
    { n: 1, label: "开录", state: "pending", meta: "" },
    { n: 2, label: "跟随", state: "pending", meta: "" },
    { n: 3, label: "复原", state: "pending", meta: "" },
    { n: 4, label: "保存", state: "pending", meta: "" },
  ];
  let primary = null;
  let alt = null;
  let beat = 1;
  let note = null;

  if (r === "starting" || state.pending.record_start) {
    steps[0].state = "processing"; steps[0].meta = "开始中…";
    primary = { label: "开始中…", processing: true, enabled: false, keys: [] };
  } else if (r === "saving") {
    beat = 4;
    steps.slice(0, 3).forEach((st) => (st.state = "done"));
    steps[0].meta = seg ? `完成 · ${clock(seg.startedAt)}` : "完成";
    steps[1].meta = seg && seg.followed ? "完成" : "未跟随";
    steps[2].meta = seg && seg.restored ? "完成" : "未复原";
    steps[3].state = "processing"; steps[3].meta = "保存中…";
    primary = { label: "保存中…", processing: true, enabled: false, keys: [] };
    note = "正在等待最终保存结果, 期间锁定开始录制, 结束批次和更换设备.";
  } else if (recordingLike(state) && seg) {
    steps[0].state = "done"; steps[0].meta = `完成 · ${clock(seg.startedAt)}`;
    if (!seg.followed) {
      beat = 2;
      steps[1].state = "next";
      primary = primaryAction(state, "follow", "开始跟随");
    } else {
      beat = 3;
      steps[1].state = "done"; steps[1].meta = `完成 · 录制内 ${mmss(seg.followedAtSec)}`;
      if (state.teleop === "following" && inTransition(state)) {
        steps[1].state = "processing"; steps[1].meta = "过渡中 · 请保持站稳";
        primary = { label: "过渡中", processing: true, enabled: false, keys: [], reason: "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳" };
      } else if (state.teleop === "following") {
        steps[1].state = "active"; steps[1].meta = "进行中 · 执行任务";
        steps[2].state = "next";
        primary = primaryAction(state, "restore", "复原");
        note = "执行任务中. 任务做完再点复原.";
      } else if (state.teleop === "restoring") {
        steps[2].state = "processing"; steps[2].meta = "复原中…";
        primary = { label: "复原中…", processing: true, enabled: false, keys: [], reason: "复原过渡中 (约 2 s)" };
      } else if (state.teleop === "hold") {
        steps[1].state = "active"; steps[1].meta = "已中断 · 需重新跟随";
        steps[2].state = "next";
        primary = primaryAction(state, "follow", "重新跟随");
        alt = primaryAction(state, "restore", "直接复原");
        note = "输入已恢复, 需要重新跟随.";
      } else if (seg.restored) {
        beat = 4;
        steps[2].state = "done"; steps[2].meta = "完成";
        steps[3].state = "next";
        primary = primaryAction(state, "stop_save", "停止并保存");
      } else {
        steps[2].state = "next";
        primary = primaryAction(state, "restore", "复原");
      }
    }
    if (state.rec.state === "unknown") {
      // 录制中状态未知: 保持当前拍, 变灰; 停止入口保持可用 (5.8 拍的推导).
      primary = primaryAction(state, "stop_save", "停止并保存");
      alt = null;
      note = "录制状态未知, 板端可能仍在录制. 停止入口保持可用; 恢复连接后读取状态再决定, 不要重启采集.";
    }
  } else {
    steps[0].state = "next";
    primary = primaryAction(state, "record_start", "开始录制");
  }
  return { beat, steps, primary, alt, note };
}
