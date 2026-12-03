import { newCalibration, startCalibration } from "./calibration.js";
import { DEVICES, T } from "./config.js";
import { guard } from "./guards.js";
import { resetChecks } from "./readiness-transitions.js";
import { beginStarting, confirmRecording, doFollow, doRestore, doStop } from "./recording.js";
import { log } from "./state.js";
import { elapsed } from "./teleop-state.js";
import { mmss } from "./time.js";

// 返回 Promise<{ok} | {confirm:{code,text,confirmLabel}} | {error}>. 与 5.14 的命令回执一致: 先回执, 状态由推送更新.
export function executeCommand(runtime, cmd, args = {}) {
  const { state, emit, later } = runtime;
  const who = args.who || "操作员 (页面)";
  const g = guard(state, cmd);
  if (g && g.hard) return Promise.resolve({ error: g.hard, code: g.code });
  if (g && g.soft && !args.confirmed) return Promise.resolve({ confirm: g.soft });

  const ack = (fn, ms = T.ack) => new Promise((resolve) => {
    state.pending[cmd] = true;
    emit();
    later(ms, () => { delete state.pending[cmd]; fn(); resolve({ ok: true }); });
  });

  switch (cmd) {
    case "record_start": return ack(() => beginStarting(state, later, who));
    case "follow": return ack(() => doFollow(state, who));
    case "restore": return ack(() => doRestore(state, later, who));
    case "stop_save": return ack(() => doStop(state, later, who));
    case "wrap_up":
      return ack(() => {
        log(state, who, "一键收尾");
        doStop(state, later, "系统 (一键收尾)");
        if (state.teleop !== "standby" && state.teleop !== "restoring") doRestore(state, later, "系统 (一键收尾)");
      });
    case "open_review":
      if (!state.review) return Promise.resolve({ error: "没有待验收的段" });
      state.review.opened = true;
      emit();
      return Promise.resolve({ ok: true });
    case "refresh_status":
      return ack(() => {
        if (state.resultUnknown) { confirmRecording(state); log(state, "系统", "刷新状态: 已确认开始录制", "ok"); }
      }, T.refresh);
    case "publish_toggle":
      return ack(() => { state.publish = !state.publish; log(state, who, state.publish ? "打开发布许可" : "关闭发布许可", state.publish ? "info" : "warn"); });
    case "mark": {
      const at = elapsed(state);
      state.seg.marks.push({ tag: args.tag, at, note: args.note || "" });
      log(state, who, `标记异常: ${args.tag} (录制内 ${mmss(at)})`, "warn");
      emit();
      return Promise.resolve({ ok: true, at: mmss(at) });
    }
    case "set_check": {
      const { field, value } = args;
      state[field] = value;
      if (field === "calibrated" && !value) state.previewOk = false;
      emit();
      return Promise.resolve({ ok: true });
    }
    case "select_robot_mode": {
      if (state.rec.state !== "idle" || state.review) return Promise.resolve({ error: "仅在待录制时可更换使能方式" });
      if (state.robotEnable === "enabling") return Promise.resolve({ error: "正在使能, 请等待结果" });
      if (state.robotMode === args.mode) return Promise.resolve({ ok: true });
      state.robotMode = args.mode;
      state.robotReady = false;
      log(state, who, `选择使能方式: ${args.mode === "web" ? "网页使能" : "板端人工使能"}`);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "robot_enable":
      return ack(() => {
        state.robotEnable = "enabling";
        log(state, who, "下发使能");
        later(T.enable, () => {
          if (state.robotEnable !== "enabling") return;
          state.robotEnable = "enabled";
          log(state, "系统", "机器人已使能, 推理中", "ok");
        });
      });
    case "select_device": {
      if (state.rec.state !== "idle" || state.review || state.teleop !== "standby") return Promise.resolve({ error: "仅在待录制且目标处于站姿时可更换设备" });
      if (state.device === args.device) return Promise.resolve({ ok: true });
      const had = !!state.device;
      state.device = args.device;
      state.deviceState = "connecting";
      state.picoHands = false;
      state.inputFault = null;
      resetChecks(state, had ? "已更换输入设备, 标定与预览核对需重新完成" : null);
      log(state, who, `选择输入设备 ${DEVICES[args.device]}`);
      emit();
      later(T.connect, () => {
        state.deviceState = "connected";
        if (state.device === "pico") later(T.picoHands, () => { state.picoHands = true; });
      });
      return Promise.resolve({ ok: true });
    }
    case "calib_open": {
      if (state.device === "pico") { resetChecks(state, "请在头显内重新校准"); emit(); return Promise.resolve({ ok: true }); }
      if (state.rec.state !== "idle" && state.rec.state !== "error") return Promise.resolve({ error: "录制期间不可标定, 请先停止并保存" });
      state.calib = newCalibration();
      if (state.teleop !== "standby") { doRestore(state, later, "系统 (标定前)"); }
      else log(state, "系统", "标定前确认目标处于复原状态");
      emit();
      return Promise.resolve({ ok: true });
    }
    case "calib_ready": state.calib.ready = args.value; emit(); return Promise.resolve({ ok: true });
    case "calib_start":
      startCalibration(state, later, who);
      emit();
      return Promise.resolve({ ok: true });
    case "calib_retry": state.calib = newCalibration(); emit(); return Promise.resolve({ ok: true });
    case "calib_close": {
      if (state.calib && state.calib.stage > 1 && state.calib.stage < 5) log(state, who, "取消标定", "warn");
      state.calib = null; emit(); return Promise.resolve({ ok: true });
    }
    case "recalibrate": {
      resetChecks(state, state.device === "pico" ? "需在头显内重新校准, 并重新核对预览" : null);
      emit();
      return state.device === "pnlink" ? executeCommand(runtime, "calib_open", args) : Promise.resolve({ ok: true });
    }
    case "change_wearer": {
      state.lastWearer = args.wearer;
      if (state.batch) state.batch.wearer = args.wearer;
      resetChecks(state, `更换穿戴者为 ${args.wearer}, 需重新${state.device === "pico" ? "在头显内校准" : "标定"}并核对预览`);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "batch_rename": if (state.batch && args.name) { state.batch.name = args.name.trim().slice(0, 40); emit(); } return Promise.resolve({ ok: true });
    case "batch_set_target": if (state.batch) { state.batch.target = Math.max(0, parseInt(args.target, 10) || 0) || null; emit(); } return Promise.resolve({ ok: true });
    case "batch_start": {
      const b = state.batch;
      const task = (args.task || b.task).trim() || "teleop";
      const changed = task !== b.task;
      state.batchApplying = changed ? "正在应用任务名并重启遥操…" : "正在开始本批次…";
      emit();
      return new Promise((resolve) => later(changed ? T.teleopRestart : T.batchStart, () => {
        b.task = task; b.state = "open"; state.batchApplying = null;
        if (args.meta) {
          const m = args.meta;
          const n = (v) => Math.max(0, parseInt(v, 10) || 0) || null;
          b.meta = { instruction: (m.instruction || "").trim(), scene: (m.scene || "").trim(), hands: m.hands || "both", maxSec: n(m.maxSec), note: (m.note || "").trim() };
        }
        log(state, who, `开始本批次 ${b.name}, 任务 ${task}`);
        resolve({ ok: true });
      }));
    }
    case "task_apply": {
      const b = state.batch;
      const task = (args.task || "").trim();
      if (!task || task === b.task) return Promise.resolve({ ok: true });
      state.batchApplying = "正在应用任务名…";
      emit();
      return new Promise((resolve) => later(T.teleopRestart, () => {
        b.task = task; state.batchApplying = null;
        log(state, who, `任务名改为 ${task}`);
        resolve({ ok: true });
      }));
    }
    case "accept":
    case "defer":
    case "redo": {
      const r = state.review;
      const status = { accept: "accepted", defer: "deferred", redo: "redo" }[cmd];
      state.batch.segments.push({ seq: r.seq, id: r.sessionId, trial: r.trial, result: r.result, missing: r.missingTopics.length, status, completion: args.completion || null, wearer: args.wearer || state.lastWearer, note: args.note || "", tags: args.tags || [] });
      if (args.wearer) { state.lastWearer = args.wearer; state.batch.wearer = args.wearer; }
      state.review = null;
      log(state, who, { accept: `确认第 ${r.seq} 段`, defer: `第 ${r.seq} 段稍后补记`, redo: `第 ${r.seq} 段标记需重采` }[cmd], { accept: "ok", defer: "info", redo: "warn" }[cmd]);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "wizard_open": state.wizard = { robotSupported: false, exited: false, boardClosed: false, batchName: state.batch.name }; emit(); return Promise.resolve({ ok: true });
    case "wizard_set": state.wizard[args.field] = args.value; emit(); return Promise.resolve({ ok: true });
    case "exit_teleop":
      return ack(() => { state.wizard.exited = true; state.teleop = "standby"; log(state, who, "退出遥操"); }, T.exitTeleop);
    case "wizard_close": {
      const done = state.wizard && state.wizard.exited;
      if (done) {
        const segs = state.batch.segments;
        log(state, who, `结束批次 ${state.batch.name}`);
        state.oldBatch = { name: state.batch.name, pending: segs.filter((x) => x.result === "saved").length };
        state.batch = null;
        state.robotReady = false;
        state.robotEnable = "none"; // 结束批次向导中已在板端停止推理, 失能
        state.device = null; state.deviceState = "none"; state.picoHands = false;
        resetChecks(state);
      }
      state.wizard = null;
      emit();
      return Promise.resolve({ ok: true, finished: done });
    }
    case "orphan_stop":
      return ack(() => { log(state, who, `接管并停止录制 ${state.orphan.id}`); state.orphan = null; log(state, "系统", "该录制已保存, 请在数据页补记", "ok"); }, T.saving);
    case "orphan_refresh":
      return ack(() => { state.orphan = null; log(state, "系统", "刷新状态: 板端已无进行中的录制", "ok"); }, T.refresh);
    default:
      return Promise.resolve({ error: "未知命令" });
  }
}
