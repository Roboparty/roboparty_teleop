import { beatsView } from "./beats.js";
import { DEVICES, MARK_TAGS, RESTORE_NOTE, WEARERS } from "./config.js";
import { guard, wizardStep1 } from "./guards.js";
import { saveIssue } from "./recording.js";
import { allPass, boardServicesView, checklist } from "./readiness.js";
import { batchDone, openTasks, taskById } from "./tasks.js";
import { telemetryView } from "./telemetry.js";
import { inTransition, keysOf, recordingLike } from "./teleop-state.js";
import { clock, mmss } from "./time.js";

function mode(state) {
  // 保存完成后先停在单段采集流程 (复原 / 进入验收), 操作员点"进入验收"才切到段验收卡.
  if (state.review && state.review.opened) return "review";
  if (state.review) return "capturing";
  if (state.rec.state === "saving") return "saving";
  // 一段从"开始跟随"起算: 跟随后 (开录前) 同样不退回未就绪, 只告警.
  if (state.seg || state.orphan || state.rec.state === "starting" || recordingLike(state) || state.teleop !== "standby") return "capturing";
  return allPass(state) ? "ready" : "not_ready";
}

// 批次条: 标题为"任务" (一批任务); 任务下拉在前, 批次名在后. 进度显示任务的累计进度, 旁边写本批次的段数.
function batchView(state) {
  const b = state.batch;
  if (!b) return null;
  const segs = b.segments;
  const count = (st) => segs.filter((x) => x.status === st).length;
  const done = batchDone(b);
  const t = b.taskId ? taskById(state, b.taskId) : null;
  const draft = b.state === "draft";
  const busy = !!state.batchApplying;
  return {
    name: b.name, state: b.state, wearer: b.wearer,
    task: b.task, taskId: b.taskId, trial: b.trial,
    plan: b.target, // 本批次计划段数 (体验批次为 1)
    device: state.device ? DEVICES[state.device] : "—",
    done, redo: count("redo"), deferred: count("deferred"), total: segs.length,
    // 任务累计进度 = 此前各批次 + 本批次 (正式版由后端按任务汇总已确认的段).
    taskDone: t ? Math.min(t.target, t.done + done) : null, taskTarget: t ? t.target : null,
    // 下拉: 草稿期间可选 / 改选, 只列没采完的任务; 开始本批次 (或开始体验) 后锁定.
    taskOptions: draft ? openTasks(state).map((x) => ({ id: x.id, name: x.name, done: x.done, target: x.target })) : [],
    taskEditable: draft && !busy,
    taskLock: draft ? (busy ? (b.trial ? "正在开始体验" : "正在开始本批次") : "") : b.trial ? "体验批次不绑定任务" : "本批次已绑定该任务, 不可更换",
    endBlocked: guard(state, "wizard_open")?.hard,
  };
}

function precheckView(state) {
  const b = state.batch;
  if (!b || b.state !== "draft" || b.trial || !b.taskId) return null;
  const t = taskById(state, b.taskId);
  const free = Math.min(state.disk.board, state.disk.local);
  return {
    disk: { board: state.disk.board, local: state.disk.local, segs: Math.floor(free / state.disk.perSegGb), low: state.disk.low },
    old: state.oldBatch.pending > 0 ? { name: state.oldBatch.name, pending: state.oldBatch.pending } : null,
    taskId: b.taskId, task: b.task, taskDone: t ? t.done : 0, taskTarget: t ? t.target : null,
    target: b.target, meta: b.meta || {}, wearer: state.lastWearer, wearers: WEARERS,
    calibWord: state.device === "pico" ? "在头显内校准" : "标定",
    applying: state.batchApplying,
  };
}

function teleopText(state) {
  if (state.inputFault && (state.teleop === "following" || state.teleop === "hold")) return { text: "输入中断, 保持", tone: "warn" };
  if (state.teleop === "following") return inTransition(state) ? { text: "启动中", tone: "busy" } : { text: "控制中", tone: "primary" };
  if (state.teleop === "restoring") return { text: "复原中", tone: "busy" };
  if (state.teleop === "hold") return { text: "保持, 需重新跟随", tone: "warn" };
  return { text: "待启动", tone: "neutral" };
}

function recordingText(state) {
  const r = state.rec.state;
  if (r === "unknown") return { text: "状态未知", tone: "warn", timer: state.rec.wasRecording, stale: true };
  if (state.resultUnknown) return { text: "结果未知", tone: "warn" };
  if (r === "starting") return { text: "开始中…", tone: "busy" };
  if (r === "recording") return { text: "录制中", tone: "primary", timer: true };
  if (r === "saving") return { text: "保存中…", tone: "busy", timer: true };
  if (state.review && state.review.result === "saved" && !state.review.missingTopics.length) return { text: "上一段已保存", tone: "success" }; // 短文案: 1280 px 宽度下状态栏仍排一行
  if (state.review && state.review.result === "saved") return { text: "已保存 · 缺失话题", tone: "error" };
  if (state.review) return { text: "保存不完整", tone: "error" };
  return { text: "待录制", tone: "neutral" };
}

function statusbarView(state) {
  const checks = checklist(state);
  const failed = checks.filter((c) => !c.pass).length;
  const segs = state.batch ? state.batch.segments : [];
  const savedSegs = segs.filter((x) => x.result === "saved").length;
  const todo = state.oldBatch.pending + savedSegs + segs.filter((x) => x.status === "deferred").length;
  return {
    ready: failed === 0 ? { text: "就绪", tone: "success" } : { text: `未就绪 · ${failed} 项`, tone: "warn" },
    robot: state.robotLink ? { text: "已连接", tone: "success" } : { text: "连接断开", tone: "error" },
    input: !state.device ? { name: "输入设备", text: "未连接", tone: "neutral" }
      : state.deviceState === "connecting" ? { name: DEVICES[state.device], text: "连接中", tone: "busy" }
      : state.inputFault ? { name: DEVICES[state.device], text: "输入中断", tone: "error" }
      : { name: DEVICES[state.device], text: "已连接", tone: "success" },
    aux: state.aux.dj06 !== "none"
      ? { name: "DJ06", text: state.aux.dj06 === "connected" ? "已连接" : "连接断开", tone: state.aux.dj06 === "connected" ? "success" : "error" }
      : null,
    teleop: teleopText(state),
    recording: recordingText(state),
    telemetry: state.deviceState !== "connected" ? { text: "数据不可用", tone: "neutral" }
      : state.inputFault ? { text: "数据过期", tone: "warn" } : { text: "实时", tone: "success" },
    publish: { on: state.publish, processing: !!state.pending.publish_toggle },
    todo,
    tasks: 0,
  };
}


function reviewView(state) {
  const r = state.review;
  if (!r) return null;
  const error = saveIssue(r.result, r.missingTopics);
  const pending = ["accept", "defer", "redo"].find((cmd) => state.pending[cmd]) || null;
  // 穿戴者只读: 本段的穿戴者即当前穿戴者 (批次前检查选定, 或"更多 → 更换穿戴者"之后的人).
  // trialBatch: 体验批次只含一段, 验收后结束体验 (主按钮文案随之改变).
  // robotFollowing / robotRestoring: 验收时若机器人仍在跟随或复原中, 在右上角「更多」菜单提供「复原」入口 (快捷键 X 始终保留), 状态提醒写入底部「最近操作」.
  return {
    ...r, error, pending, durationText: mmss(r.duration), wearer: state.lastWearer,
    trialBatch: !!(state.batch && state.batch.trial),
    robotFollowing: state.teleop === "following" || state.teleop === "hold",
    robotRestoring: state.teleop === "restoring",
  };
}

function wizardView(state) {
  const w = state.wizard;
  if (!w) return null;
  const segs = state.batch ? state.batch.segments : [];
  const by = (k, v) => segs.filter((x) => x[k] === v).length;
  return {
    step1: wizardStep1(state),
    robotSupported: w.robotSupported,
    exited: w.exited, exiting: !!state.pending.exit_teleop,
    boardClosed: w.boardClosed,
    boardServices: boardServicesView(state),
    summary: {
      batch: state.batch ? state.batch.name : w.batchName,
      task: state.batch ? state.batch.task : null, trial: !!(state.batch && state.batch.trial),
      segments: segs.length,
      success: by("completion", "成功"), failed: by("completion", "失败"), interrupted: by("completion", "中断"),
      deferred: by("status", "deferred"), redo: by("status", "redo"),
      upload: segs.filter((x) => x.result === "saved").length,
    },
  };
}

export function buildView(state) {
  const checks = checklist(state);
  const m = mode(state);
  const firstFail = checks.find((c) => !c.pass);
  const bs = boardServicesView(state);
  const pvState = state.previewState || "live";
  return {
    mode: m,
    checks,
    passCount: checks.filter((c) => c.pass).length,
    focusPreview: m === "not_ready" && firstFail && firstFail.id === "preview",
    batch: batchView(state),
    precheck: precheckView(state),
    batchApplying: state.batchApplying, // 正在开始本批次 / 体验 (含重启遥操)
    boardServices: bs,
    beats: beatsView(state),
    seg: state.seg ? { seq: state.seg.seq, trial: state.seg.trial, sessionId: state.rec.sessionId } : null,
    orphanSessionId: state.orphan?.id ?? null,
    markedTags: state.seg ? state.seg.marks.map((m) => m.tag) : [], // 本段已标记的标签: "标记异常" 弹层按它显示多选状态
    recUnknown: state.rec.state === "unknown" && (state.rec.wasRecording || !!state.orphan),
    resultUnknown: state.resultUnknown,
    review: reviewView(state),
    statusbar: statusbarView(state),
    telemetry: telemetryView(state),
    preview: {
      state: pvState,
      available: pvState === "live",
      mockMode: pvState === "mock",
      error: pvState === "failed" ? "Viser 3D 服务端口 8080 监听失败, 请查看待机预览日志并重启应用" : "",
      human: state.deviceState === "connected",
      robotFollow: state.teleop === "following",
      heldCh: state.inputFault ? state.inputFault.ch : null,
      publishOff: !state.publish,
      device: state.device ? DEVICES[state.device] : null,
    },
    log: logView(state),
    more: {
      wrap_up: guard(state, "wrap_up"),
      recalibrate: guard(state, "calib_open"),
      change_wearer: guard(state, "change_wearer"),
      stop_board_services: guard(state, "board_services_stop"),
      recalibLabel: state.device === "pico" ? "重新校准 (头显内)" : "重新标定",
    },
    restoreNote: RESTORE_NOTE,
    markEnabled: !guard(state, "mark"),
    markTags: MARK_TAGS,
    calib: state.calib ? { ...state.calib } : null,
    wizard: wizardView(state),
    shell: { ...state.shell },
    demo: {
      ...state.demo,
      robotLink: state.robotLink,
      boardState: state.boardServices.state,
      picoState: state.picoService.state,
      previewState: pvState,
      inputFault: !!state.inputFault,
      dj06: state.aux.dj06 === "connected",
      diskLow: state.disk.low,
      device: state.device,
      readOnly: state.shell.readOnly,
      backendDisconnected: state.shell.connection !== "connected",
      mockMode: state.shell.mockMode,
    },
    wearers: WEARERS,
    lastWearer: state.lastWearer,
  };
}

// 最近操作只是文本提示, 不带动作按钮.
function logView(state) {
  return state.log.map((e) => ({ time: clock(e.t), who: e.who, text: e.text, level: e.level }));
}
