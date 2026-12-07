import { CHANNELS, DEVICES } from "./config.js";
import { log } from "./state.js";
import { recordingLike } from "./teleop-state.js";

// 页面级告警 (原顶部告警条): 对象 + 问题 + 下一步, 附可执行的动作. 出现时由 syncAlerts 写入"最近操作".
export function alertsView(state) {
  const out = [];
  if (state.orphan) {
    out.push(state.orphan.takeover
      ? { id: "orphan", key: "orphan-takeover", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 不是本页发起的.`, next: "先确认并保存这段录制, 再继续.", actions: [{ act: "cmd", cmd: "orphan_stop", label: "停止并保存这段录制", confirm: true }] }
      : { id: "orphan", key: "orphan-board", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 页面无法接管.`, next: "请在板端停止并确认保存结果, 完成后刷新状态.", actions: [{ act: "cmd", cmd: "orphan_refresh", label: "已在板端处理, 刷新状态" }] });
  }
  if (state.rec.state === "unknown" && state.rec.wasRecording) {
    out.push({ id: "recunknown", level: "warn", object: "录制状态", problem: "超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制.", next: "检查机器人网线与连接. 恢复后读取状态再决定, 不要重启采集." });
  }
  if (state.inputFault) {
    out.push({ id: "input", level: "error", object: `${DEVICES[state.device]} ${CHANNELS[state.inputFault.ch]}`, problem: `输入已中断${state.teleop !== "standby" ? ", 该路目标保持并停止跟随" : ""}.`,
      next: recordingLike(state) ? "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾." : "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则复原.",
      actions: recordingLike(state) ? [{ act: "ui", ui: "mark-open", label: "标记异常" }] : [] });
  }
  if (!state.publish) {
    out.push({ id: "publish", level: "warn", object: "发布许可", problem: "已关闭, 目标不会发给机器人. 预览, 计时, 录制照常.", next: "需要机器人跟随时打开发布许可.", actions: [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可", keys: [{ dev: "键盘", key: "E" }] }] });
  }
  if (state.aux.dj06 === "disconnected") {
    out.push({ id: "dj06", level: "warn", object: "DJ06", problem: "连接断开. 页面按钮和键盘快捷键仍可用.", next: recordingLike(state) ? "如有进行中的录制, 先用页面停止并保存, 再重连设备." : "重连设备后重启遥操 (设置页)." });
  }
  if (state.disk.low) {
    out.push({ id: "disk", level: "warn", object: "板端磁盘", problem: `剩余空间低 (${state.disk.board} GB, 约可再录 ${Math.floor(state.disk.board / state.disk.perSegGb)} 段). 空间不足会导致保存不完整.`, next: "先去数据页回传并清理, 再继续采集.", actions: [{ act: "nav-closed", label: "去数据页清理", target: "数据页" }] });
  }
  return out.map((a) => ({ ...a, key: a.key || a.id }));
}

// 新出现的告警写一条日志 (来源: 系统); 持续期间不重复写, 解除后再次出现时重新写.
export function syncAlerts(state) {
  const now = alertsView(state);
  const prev = state.alertsActive || new Set();
  for (const a of [...now].reverse()) {
    if (!prev.has(a.key)) {
      log(state, "系统", `${a.object}: ${a.problem} ${a.next}`, a.level);
      state.log[0].alert = a.key;
    }
  }
  state.alertsActive = new Set(now.map((a) => a.key));
}
