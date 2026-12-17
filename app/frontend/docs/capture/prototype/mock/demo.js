import { beatsView } from "./beats.js";
import { BOARD_SESSIONS } from "./config.js";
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
        if (state.rec.wasRecording || state.orphan) { state.rec.state = "recording"; log(state, "系统", "连接已恢复, 板端仍在录制", "ok"); }
        else if (!state.resultUnknown && !state.seg) {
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
      if (state.orphan) return;
      if (state.seg || state.review || state.pending.record_start || state.rec.state === "starting" || state.rec.state === "saving") {
        log(state, "演示", "请先完成当前段的录制与验收, 再注入板端录制", "warn");
        emit();
        return;
      }
      const startedAt = now() - 95000;
      const id = sessionId(startedAt);
      state.orphan = { id, takeover: state.demo.orphanTakeover };
      Object.assign(state.rec, { state: state.robotLink ? "recording" : "unknown", startedAt, frozenAt: now(), sessionId: id, wasRecording: false });
      state.boardRecording = { state: "recording", startedAt, sessionId: id };
      state.resultUnknown = false;
      emit();
    },
    boardState(next) {
      const state = getState();
      const bs = state.boardServices;
      bs.state = next;
      bs.busyAction = null;
      if (next === "running") {
        for (const s of BOARD_SESSIONS) bs.sessions[s.name] = true;
        state.robotLink = true;
        if (state.rec.state === "unknown" && !state.resultUnknown && (!state.seg || state.rec.wasRecording)) state.rec.state = state.orphan || state.rec.wasRecording ? "recording" : "idle";
        bs.message = "";
      } else if (next === "stopped") {
        for (const s of BOARD_SESSIONS) bs.sessions[s.name] = false;
        state.robotLink = false;
        state.rec.state = "unknown";
        bs.message = "";
      } else if (next === "partial") {
        bs.sessions = { inference_session: true, joy_session: false, dexhand_session: true, capture_session: false };
        state.robotLink = false;
        state.rec.state = "unknown";
        bs.message = "";
      } else {
        for (const s of BOARD_SESSIONS) bs.sessions[s.name] = false;
        state.robotLink = false;
        state.rec.state = "unknown";
        bs.message = "SSH 连接超时 (192.168.137.250), 请检查机器人网线与供电.";
      }
      emit();
    },
    picoState(next) {
      const state = getState();
      const ps = state.picoService;
      ps.state = next;
      ps.busyAction = null;
      if (next === "running") {
        ps.message = "";
      } else if (next === "stopped") {
        ps.message = "XRoboToolkit PC Service 当前未运行, 点击「启动 PC Service」可由应用拉起.";
      } else if (next === "failed") {
        ps.message = "启动失败: 端口 63901 已被占用或权限不足.";
      } else if (next === "not_installed") {
        ps.message = "本机未找到 /opt/apps/roboticsservice, 请先安装 XRoboToolkit PC Service.";
      }
      emit();
    },
    previewState(next) {
      const state = getState();
      state.previewState = next;
      emit();
    },
    shell(key, value) {
      const state = getState();
      if (key === "backendDisconnected") state.shell.connection = value ? "reconnecting" : "connected";
      else state.shell[key] = value;
      emit();
    },
    devicePress,
  };
}
