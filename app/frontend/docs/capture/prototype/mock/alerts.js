import { BOARD_SESSIONS, CHANNELS, DEVICES } from "./config.js";
import { log } from "./state.js";
import { recordingLike } from "./teleop-state.js";

// 页面级与步骤级状态告警: 对象 + 问题 + 下一步. 出现时由 syncAlerts 写入底部"最近操作", 不在步骤区内弹出提示框.
export function alertsView(state) {
  const out = [];
  if (state.orphan) {
    out.push(state.orphan.takeover
      ? { id: "orphan", key: "orphan-takeover", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 不是本页发起的.`, next: "采集操作受阻时, 可按弹窗提示停止并保存." }
      : { id: "orphan", key: "orphan-board", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 页面无法接管.`, next: "请在板端停止并确认保存结果, 再按弹窗提示刷新状态." });
  }
  if (state.rec.state === "unknown" && state.rec.wasRecording) {
    out.push({ id: "recunknown", level: "warn", object: "录制状态", problem: "超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制.", next: "检查机器人网线与连接. 恢复后读取状态再决定, 不要重启采集." });
  }
  const bs = state.boardServices;
  if (bs && !bs.busyAction && !(state.robotLink && state.rec.state !== "unknown") && !state.rec.wasRecording) {
    if (bs.state === "stopped") {
      out.push({ id: "board", key: "board-stopped", level: "warn", object: "板端服务", problem: "SSH 已连通, 板端服务尚未启动.", next: "点击「启动板端服务」一键拉起 (也兼容板端手动启动)." });
    } else if (bs.state === "partial") {
      const missing = BOARD_SESSIONS.filter((s) => !bs.sessions[s.name]).map((s) => s.name);
      const missingDesc = missing.length ? ` (缺少: ${missing.join(", ")})` : "";
      out.push({ id: "board", key: "board-partial", level: "warn", object: "板端服务", problem: `检测到部分残留 screen 会话${missingDesc}, 录制服务未就绪.`, next: "请先停止板端服务再重新启动." });
    } else if (bs.state === "unknown") {
      out.push({ id: "board", key: "board-unknown", level: "error", object: "板端服务", problem: bs.message || "未连接到机器人.", next: "请检查网线与供电后点击「重新检查」." });
    }
  }
  const ps = state.picoService;
  if (state.device === "pico" && ps && !ps.busyAction && ps.state !== "running" && ps.state !== "starting") {
    const isErr = ps.state === "failed" || ps.state === "not_installed";
    const logHint = isErr && ps.logPath ? ` 日志: ${ps.logPath}.` : "";
    out.push({
      id: "pico",
      key: `pico-${ps.state}`,
      level: isErr ? "error" : "warn",
      object: "PICO PC Service",
      problem: `${ps.message || "PC Service 未运行."}${logHint}`,
      next: ps.state === "not_installed" ? "请先安装 XRoboToolkit PC Service 后重新检查." : "点击「启动 PC Service」或排查后重新检查.",
    });
  }
  if (state.device === "pico" && state.deviceState === "connected" && ps?.state === "running" && !state.picoHands) {
    out.push({ id: "pico-hands", level: "warn", object: "PICO 左手, 右手", problem: "无有效数据.", next: "请在头显内核对 PC Server 地址, 完成校准并开启 Send." });
  }
  if (state.inputFault) {
    out.push({ id: "input", level: "error", object: `${DEVICES[state.device]} ${CHANNELS[state.inputFault.ch]}`, problem: `输入已中断${state.teleop !== "standby" ? ", 该路目标保持并停止跟随" : ""}.`,
      next: recordingLike(state) ? "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾." : "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则复原." });
  }
  if (!state.publish) {
    out.push({ id: "publish", level: "warn", object: "发布许可", problem: "已关闭, 目标不会发给机器人. 预览, 计时, 录制照常.", next: "需要机器人跟随时打开发布许可." });
  }
  if (state.aux.dj06 === "disconnected") {
    out.push({ id: "dj06", level: "warn", object: "DJ06", problem: "连接断开. 页面按钮和键盘快捷键仍可用.", next: recordingLike(state) ? "如有进行中的录制, 先用页面停止并保存, 再重连设备." : "重连设备后重启遥操 (设置页)." });
  }
  if (state.disk.low) {
    out.push({ id: "disk", level: "warn", object: "板端磁盘", problem: `剩余空间低 (${state.disk.board} GB, 约可再录 ${Math.floor(state.disk.board / state.disk.perSegGb)} 段). 空间不足会导致保存不完整.`, next: "先去数据页回传并清理, 再继续采集." });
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
