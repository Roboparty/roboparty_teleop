import { beatsView } from "./beats.js";
import { log } from "./state.js";
import { deviceWho } from "./teleop-state.js";
import { now, sessionId } from "./time.js";

export function createDemo({ getState, emit, command }) {
  // ---------- 设备按键: 采集设备触发的动作, 与页面同一套状态 (4.4.4 规则 1) ----------
  function devicePress() {
    const state = getState();
    const v = beatsView(state);
    const p = v.primary;
    const who = deviceWho(state);
    if (!p || !p.cmd || !p.enabled) return Promise.resolve({ error: "当前没有可由设备触发的下一步" });
    return command(p.cmd, { who, confirmed: true });
  }

  // ---------- 演示: 故障注入 ----------
  return {
    set(key, value) {
      const state = getState();
      state.demo[key] = value;
      emit();
    },
    robotLink(on) {
      const state = getState();
      if (on === state.robotLink) return;
      state.robotLink = on;
      if (!on) {
        state.rec.frozenAt = now();
        state.rec.state = "unknown";
        if (!state.rec.wasRecording) log(state, "系统", "录制状态超过 3 秒未更新", "error"); // 录制中失联由告警写入日志
      } else {
        if (state.rec.wasRecording) { state.rec.state = "recording"; log(state, "系统", "连接已恢复, 板端仍在录制", "ok"); }
        else {
          state.rec.state = "idle";
          if (state.robotReady) { state.robotReady = false; log(state, "系统", "链路重连, 已取消\"板端人工使能\"确认", "warn"); }
        }
      }
      emit();
    },
    inputFault(on) {
      const state = getState();
      if (on) {
        if (state.deviceState !== "connected") return;
        state.inputFault = { ch: "right", at: now() };
      } else if (state.inputFault) {
        state.inputFault = null;
        if (state.teleop === "following") state.teleop = "hold";
        log(state, "系统", "输入已恢复, 需要重新跟随", "ok");
      }
      emit();
    },
    dj06(on) {
      const state = getState();
      state.aux.dj06 = on ? "connected" : "disconnected";
      if (on) log(state, "系统", "DJ06 已重连", "ok"); // 断开由告警写入日志
      emit();
    },
    diskLow(on) {
      const state = getState();
      state.disk.low = on;
      state.disk.board = on ? 12 : 186;
      emit();
    },
    orphan() {
      const state = getState();
      state.orphan = { id: sessionId(now() - 95000), takeover: state.demo.orphanTakeover };
      emit();
    },
    devicePress,
  };
}
