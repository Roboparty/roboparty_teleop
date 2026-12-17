import { newCalibration, startCalibration } from "./calibration.js";
import { BOARD_SESSIONS, DEVICES, ROBOT_CONTROL_BY_ID, T } from "./config.js";
import { guard } from "./guards.js";
import { resetChecks } from "./readiness-transitions.js";
import { beginStarting, doFollow, doRestore, doStop, refreshRecording } from "./recording.js";
import { log } from "./state.js";
import { boardStopReason } from "./readiness.js";
import { diskCheck, settleBatch, taskById, trialTaskName } from "./tasks.js";
import { elapsed } from "./teleop-state.js";
import { mmss } from "./time.js";

// 更换穿戴者 (批次前检查的任务配置, 更多菜单两个入口共用; 段验收中只读): 新穿戴者需重新标定并核对预览.
function changeWearer(state, wearer) {
  state.lastWearer = wearer;
  if (state.batch) state.batch.wearer = wearer;
  resetChecks(state, `更换穿戴者为 ${wearer}, 需重新${state.device === "pico" ? "在头显内校准" : "标定"}并核对预览`);
}

function openWizard(state) {
  state.wizard = { robotSupported: false, exited: false, boardClosed: false, batchName: state.batch.name };
}

// 返回 Promise<{ok} | {confirm:{code,title,text,confirmLabel}} | {resolve:{code,title,text,confirmLabel,cmd}} | {error}>. 与 5.14 的命令回执一致: 先回执, 状态由推送更新.
export function executeCommand(runtime, cmd, args = {}) {
  const { state, emit, later, source = "browser" } = runtime;
  const who = args.who || "操作员 (页面)";
  if (cmd === "claim_control") {
    state.shell.readOnly = false;
    log(state, who, "已接管本窗口操作权", "ok");
    emit();
    return Promise.resolve({ ok: true });
  }
  if (state.shell.readOnly && source === "browser") {
    return Promise.resolve({ error: "当前为只读观看 (另一窗口持有操作权), 请先点击顶部「接管操作」", code: "NOT_OPERATOR" });
  }
  const g = guard(state, cmd, args);
  if (g && g.hard) return Promise.resolve({ error: g.hard, code: g.code });
  if (g && g.soft && !args.confirmed) return Promise.resolve({ confirm: g.soft });
  if (g && g.resolve) return Promise.resolve({ resolve: g.resolve });

  const ack = (fn, ms = T.ack) => new Promise((resolve) => {
    state.pending[cmd] = true;
    emit();
    later(ms, () => { delete state.pending[cmd]; resolve(fn() ?? { ok: true }); });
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
      if (state.review.trial) {
        log(state, "系统", "首段试采: 建议先去数据页回传并回放首段, 确认质检无误再继续正式采集");
      }
      if (state.teleop === "restoring") {
        log(state, "系统", "机器人正在复原中, 请等待目标回到站姿");
      } else if (state.teleop === "following" || state.teleop === "hold") {
        log(state, "系统", "机器人仍在跟随, 建议复原 (可按 X 或在右上角「更多」菜单复原). 复原只让目标回站姿, 不等于停机.", "warn");
      }
      emit();
      return Promise.resolve({ ok: true });
    case "refresh_status":
      return ack(() => refreshRecording(state), T.refresh);
    case "publish_toggle":
      return ack(() => { state.publish = !state.publish; log(state, who, state.publish ? "打开发布许可" : "关闭发布许可", state.publish ? "info" : "warn"); });
    // 标记异常: 标签是多选 — 同一个标签每段只记一次 (再点即取消), 自动带上录制内时刻.
    case "mark": {
      const marks = state.seg.marks;
      const same = marks.filter((m) => m.tag === args.tag);
      if (args.off) {
        if (same.length) {
          state.seg.marks = marks.filter((m) => m.tag !== args.tag);
          log(state, who, `取消标记: ${args.tag} (录制内 ${mmss(same[0].at)})`);
          emit();
        }
        return Promise.resolve({ ok: true, off: true });
      }
      if (same.length) return Promise.resolve({ ok: true, at: mmss(same[0].at) });
      const at = elapsed(state);
      marks.push({ tag: args.tag, at, note: args.note || "" });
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
      if (state.robotControlBusyAction) return Promise.resolve({ error: "板端使能操作正在进行, 请等待结果" });
      if (state.robotMode === args.mode) return Promise.resolve({ ok: true });
      state.robotMode = args.mode;
      state.robotReady = false;
      log(state, who, `选择使能方式: ${args.mode === "web" ? "网页使能" : "板端人工使能"}`);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "robot_control": {
      const spec = ROBOT_CONTROL_BY_ID[args.action];
      if (!spec) return Promise.resolve({ error: "未知的板端控制操作" });
      state.robotControlBusyAction = spec.id;
      if (spec.group !== "normal") state.robotReady = false;
      log(state, who, `下发板端服务: ${spec.label}`);
      emit();
      return new Promise((resolve) => later(T.robotControl, () => {
        state.robotControlBusyAction = null;
        state.robotControlLast = { action: spec.id, label: spec.label, status: "succeeded", message: spec.successMsg };
        log(state, "系统", `${spec.label}: ${spec.successMsg}`, "ok");
        resolve({ ok: true });
      }));
    }
    case "board_services_check": {
      const bs = state.boardServices;
      bs.busyAction = "check";
      emit();
      return new Promise((resolve) => later(T.boardCheck, () => {
        bs.busyAction = null;
        const label = "检查板端会话";
        if (bs.state === "unknown") {
          bs.lastResult = { action: "check", label, status: "unknown", message: bs.message || "无法确认板端会话状态, 请检查机器人网线与供电" };
          log(state, who, `${label}: ${bs.lastResult.message}`, "warn");
          resolve({ ok: false });
          return;
        }
        const aliveCount = BOARD_SESSIONS.filter((s) => bs.sessions[s.name]).length;
        if (aliveCount === BOARD_SESSIONS.length) {
          bs.state = "running";
          bs.message = "4 个板端 screen 会话运行中";
        } else if (aliveCount === 0) {
          bs.state = "stopped";
          bs.message = "SSH 已连通, 4 个板端 screen 会话均未运行";
          if (state.wizard?.exited) state.wizard.boardClosed = true;
        } else {
          bs.state = "partial";
          bs.message = `检测到 ${aliveCount} / ${BOARD_SESSIONS.length} 个板端 screen 会话`;
        }
        bs.lastResult = { action: "check", label, status: "succeeded", message: bs.message };
        log(state, who, `${label}: ${bs.message}`, bs.state === "running" ? "ok" : "warn");
        resolve({ ok: true });
      }));
    }
    case "board_services_start": {
      const bs = state.boardServices;
      const ego = !!args.ego;
      state.robotReady = false;
      bs.busyAction = "start";
      bs.lastResult = null;
      log(state, who, `启动板端服务${ego ? " (启用 EGO 双目相机)" : ""}`);
      emit();
      return new Promise((resolve) => later(T.boardStart, () => {
        bs.busyAction = null;
        for (const s of BOARD_SESSIONS) bs.sessions[s.name] = true;
        bs.state = "running";
        bs.message = "4 个板端 screen 会话已启动";
        bs.lastResult = { action: "start", label: "启动板端服务", status: "succeeded", message: "4 个板端会话已拉起, 等待录制服务就绪" };
        state.robotLink = true;
        state.rec.state = "idle";
        log(state, "系统", "板端服务已启动, 已读到录制状态: 待录制", "ok");
        resolve({ ok: true });
      }));
    }
    case "board_services_stop": {
      const bs = state.boardServices;
      state.robotReady = false;
      bs.busyAction = "stop";
      bs.lastResult = null;
      log(state, who, "停止板端服务");
      emit();
      return new Promise((resolve) => later(T.boardStop, () => {
        // 确认弹窗和等待期间的状态变化不能绕过真正停止前的核对.
        const reason = boardStopReason(state, { ignoreBusy: true });
        bs.busyAction = null;
        if (reason) {
          bs.lastResult = { action: "stop", label: "停止板端服务", status: "failed", message: reason };
          log(state, "系统", `未停止板端服务: ${reason}`, "warn");
          resolve({ error: reason, code: "BOARD_STOP_BLOCKED" });
          return;
        }
        if (state.demo.boardStopFail) {
          state.demo.boardStopFail = false;
          bs.lastResult = {
            action: "stop",
            label: "停止板端服务",
            status: "failed",
            message: "SSH 执行 stop_rp1_teleop.sh 超时, 请在板端确认会话状态",
            logPath: "/tmp/rp_app/board_services_stop.log",
          };
          log(state, "系统", `停止板端服务失败: ${bs.lastResult.message}${bs.lastResult.logPath ? ` (日志: ${bs.lastResult.logPath})` : ""}`, "error");
          resolve({ ok: false });
          return;
        }
        for (const s of BOARD_SESSIONS) bs.sessions[s.name] = false;
        bs.state = "stopped";
        bs.message = "4 个板端 screen 会话均已退出";
        bs.lastResult = { action: "stop", label: "停止板端服务", status: "succeeded", message: "已确认 4 个板端 screen 会话均已退出" };
        state.robotLink = false;
        state.rec.state = "unknown";
        if (state.wizard && state.wizard.exited) state.wizard.boardClosed = true;
        log(state, "系统", "已确认 4 个板端 screen 会话均已退出", "ok");
        resolve({ ok: true });
      }));
    }
    case "pico_service_check": {
      const ps = state.picoService;
      ps.busyAction = "check";
      emit();
      return new Promise((resolve) => later(T.picoCheck, () => {
        ps.busyAction = null;
        const detail = ps.state === "running"
          ? "运行中"
          : `${ps.message || "未运行"}${ps.logPath ? ` (日志: ${ps.logPath})` : ""}`;
        const lv = ps.state === "running" ? "ok" : ps.state === "failed" || ps.state === "not_installed" ? "error" : "warn";
        log(state, who, `检查 PICO PC Service: ${detail}`, lv);
        resolve({ ok: true });
      }));
    }
    case "pico_service_start": {
      const ps = state.picoService;
      ps.busyAction = "start";
      ps.state = "starting";
      ps.message = "";
      log(state, who, "启动 XRoboToolkit PC Service");
      emit();
      return new Promise((resolve) => later(T.picoStart, () => {
        ps.busyAction = null;
        ps.state = "running";
        ps.managedByApp = true;
        ps.message = "";
        log(state, "系统", "XRoboToolkit PC Service 已启动", "ok");
        if (state.device === "pico" && state.deviceState !== "connected") {
          state.deviceState = "connecting";
          later(T.connect, () => {
            if (state.device !== "pico" || state.deviceState !== "connecting") return;
            state.deviceState = "connected";
            later(T.picoHands, () => { if (state.device === "pico") state.picoHands = true; });
          });
        }
        resolve({ ok: true });
      }));
    }
    case "select_device": {
      if (state.rec.state !== "idle" || state.review || state.teleop !== "standby") return Promise.resolve({ error: "仅在待录制且目标处于站姿时可更换设备" });
      if (state.device === args.device) return Promise.resolve({ ok: true });
      const had = !!state.device;
      state.device = args.device;
      state.picoHands = false;
      state.inputFault = null;
      resetChecks(state, had ? "已更换输入设备, 标定与预览核对需重新完成" : null);
      log(state, who, `选择输入设备 ${DEVICES[args.device]}`);
      if (args.device === "pico" && state.picoService.state !== "running") {
        state.deviceState = "none";
        emit();
        return Promise.resolve({ ok: true });
      }
      state.deviceState = "connecting";
      emit();
      later(T.connect, () => {
        if (state.device !== args.device || state.deviceState !== "connecting") return;
        state.deviceState = "connected";
        if (state.device === "pico") later(T.picoHands, () => { if (state.device === "pico") state.picoHands = true; });
      });
      return Promise.resolve({ ok: true });
    }
    // 所有标定入口共用: 打开引导本身不改变就绪; 真正开始标定 (第 ② 步) 后旧标定作废, 见 startCalibration.
    case "recalibrate":
    case "calib_open": {
      if (state.device === "pico") { resetChecks(state, "需在头显内重新校准, 并重新核对预览"); emit(); return Promise.resolve({ ok: true }); }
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
      if (state.calib && state.calib.stage > 1 && state.calib.stage < 5) log(state, who, "取消标定, 本次标定作废, 需重新标定", "warn");
      state.calib = null; emit(); return Promise.resolve({ ok: true });
    }
    case "change_wearer": {
      changeWearer(state, args.wearer);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "batch_rename": {
      const name = (args.name || "").trim().slice(0, 40);
      if (state.batch && name && name !== state.batch.name) { state.batch.name = name; log(state, who, `批次名改为 ${name}`); emit(); }
      return Promise.resolve({ ok: true });
    }
    // 选择任务 (只在批次条的下拉): 草稿期间可改选, 不弹确认; 开始本批次时锁定. 本批次计划段数默认为任务剩余段数.
    case "task_select": {
      const b = state.batch;
      const t = taskById(state, args.taskId);
      if (!t) return Promise.resolve({ error: "该任务不存在或已下线" });
      if (t.done >= t.target) return Promise.resolve({ error: `任务 ${t.name} 已采完` });
      if (b.taskId === t.id) return Promise.resolve({ ok: true });
      Object.assign(b, { taskId: t.id, task: t.name, trial: false, target: t.target - t.done });
      log(state, who, `为本批次选择任务 ${t.name}`);
      emit();
      return Promise.resolve({ ok: true });
    }
    // 体验一段 (准备清单第 1 步): 不绑定任务, 自动生成任务名, 只录一段, 跳过批次前检查.
    case "trial_select": {
      const b = state.batch;
      Object.assign(b, { taskId: null, task: trialTaskName(), trial: true, target: 1 });
      log(state, who, `体验一段, 不绑定任务 (任务名 ${b.task})`);
      emit();
      return Promise.resolve({ ok: true });
    }
    case "trial_cancel": {
      const b = state.batch;
      Object.assign(b, { taskId: null, task: null, trial: false, target: null });
      log(state, who, "取消体验, 请在任务栏为本批次选择任务");
      emit();
      return Promise.resolve({ ok: true });
    }
    // 开始本批次 (批次前检查) / 开始体验 (准备清单): 任务在此锁定. 任务名与遥操当前生效的不同时重启遥操.
    case "batch_start": {
      const b = state.batch;
      if ("target" in args) b.target = Math.max(0, parseInt(args.target, 10) || 0) || null;
      diskCheck(state);
      const restart = b.task !== state.teleopTask;
      const what = b.trial ? "体验" : "本批次";
      state.batchApplying = restart ? `正在应用任务名并重启遥操…` : `正在开始${what}…`;
      emit();
      return new Promise((resolve) => later(restart ? T.teleopRestart : T.batchStart, () => {
        state.teleopTask = b.task;
        b.state = "open"; state.batchApplying = null;
        if (args.meta) {
          const m = args.meta;
          const n = (v) => Math.max(0, parseInt(v, 10) || 0) || null;
          b.meta = { instruction: (m.instruction || "").trim(), scene: (m.scene || "").trim(), hands: m.hands || "both", maxSec: n(m.maxSec), note: (m.note || "").trim() };
        }
        log(state, who, b.trial ? `开始体验 ${b.name}, 任务 ${b.task} (只录一段)` : `开始本批次 ${b.name}, 绑定任务 ${b.task}`);
        // 任务配置里选了别的穿戴者: 开始后回到准备清单, 重新标定并核对预览.
        if (args.wearer && args.wearer !== state.lastWearer) changeWearer(state, args.wearer);
        resolve({ ok: true });
      }));
    }
    case "accept":
    case "defer":
    case "redo":
      // 与其他命令一样先回执: 处理期间三个按钮都锁定, 不会重复提交.
      return ack(() => {
        const r = state.review;
        if (!r) return;
        const status = { accept: "accepted", defer: "deferred", redo: "redo" }[cmd];
        // 穿戴者在段验收中只读: 记录为当前穿戴者.
        state.batch.segments.push({ seq: r.seq, id: r.sessionId, trial: r.trial, result: r.result, missing: r.missingTopics.length, status, completion: args.completion || null, wearer: state.lastWearer, note: args.note || "", tags: args.tags || [], marks: args.marks || [] });
        state.review = null;
        state.segmentActive = false;
        log(state, who, { accept: `确认第 ${r.seq} 段`, defer: `第 ${r.seq} 段稍后补记`, redo: `第 ${r.seq} 段标记需重采` }[cmd], { accept: "ok", defer: "info", redo: "warn" }[cmd]);
        // 体验批次只含一段: 验收后直接打开结束批次向导, 不回到下一段的"开始跟随".
        if (state.batch.trial) openWizard(state);
      });
    case "wizard_open": openWizard(state); emit(); return Promise.resolve({ ok: true });
    case "wizard_set": state.wizard[args.field] = args.value; emit(); return Promise.resolve({ ok: true });
    case "exit_teleop":
      return ack(() => { state.wizard.exited = true; state.teleop = "standby"; state.deviceState = "none"; state.picoHands = false; state.segmentActive = false; log(state, who, "退出遥操"); }, T.exitTeleop);
    case "wizard_close": {
      const done = state.wizard && state.wizard.exited;
      if (done) {
        const segs = state.batch.segments;
        log(state, who, state.batch.trial ? `结束体验 ${state.batch.name}` : `结束批次 ${state.batch.name}`);
        settleBatch(state);
        state.oldBatch = { name: state.batch.name, pending: segs.filter((x) => x.result === "saved").length };
        state.batch = null;
        state.robotReady = false;
        state.robotControlBusyAction = null; // 结束批次向导中已在板端停止推理, 失能
        state.device = null; state.deviceState = "none"; state.picoHands = false;
        resetChecks(state);
      }
      state.wizard = null;
      emit();
      return Promise.resolve({ ok: true, finished: done });
    }
    case "orphan_stop":
    case "orphan_refresh":
      return ack(() => {
        if (cmd === "orphan_stop") log(state, who, `接管并停止录制 ${state.orphan.id}`);
        state.orphan = null;
        Object.assign(state.rec, { state: "idle", startedAt: 0, stoppedAt: null, frozenAt: 0, wasRecording: false, sessionId: null });
        state.boardRecording = { state: "idle", startedAt: 0, sessionId: null };
        log(state, "系统", cmd === "orphan_stop" ? "该录制已保存, 请在数据页补记" : "刷新状态: 板端已无进行中的录制", "ok");
      }, cmd === "orphan_stop" ? T.saving : T.refresh);
    default:
      return Promise.resolve({ error: "未知命令" });
  }
}
