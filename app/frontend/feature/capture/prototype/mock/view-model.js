import { beatsView } from "./beats.js";
import { CHANNELS, DEVICES, MARK_TAGS, RESTORE_NOTE, WEARERS } from "./config.js";
import { guard } from "./guards.js";
import { allPass, checklist } from "./readiness.js";
import { telemetryView } from "./telemetry.js";
import { inTransition, keysOf, recordingLike } from "./teleop-state.js";
import { clock, mmss, now } from "./time.js";

function mode(state) {
  // 保存完成后先停在单段采集流程 (复原 / 进入验收), 操作员点"进入验收"才切到段验收卡.
  if (state.review && state.review.opened) return "review";
  if (state.review) return "capturing";
  if (state.rec.state === "saving") return "saving";
  // 一段从"开始跟随"起算: 跟随后 (开录前) 同样不退回未就绪, 只告警.
  if (state.rec.state === "starting" || recordingLike(state) || state.teleop !== "standby") return "capturing";
  return allPass(state) ? "ready" : "not_ready";
}

function batchView(state) {
  const b = state.batch;
  if (!b) return null;
  const segs = b.segments;
  const count = (st) => segs.filter((x) => x.status === st).length;
  return {
    name: b.name, state: b.state, task: b.task, wearer: b.wearer, target: b.target,
    device: state.device ? DEVICES[state.device] : "—",
    done: segs.filter((x) => x.status === "accepted" || x.status === "deferred").length,
    redo: count("redo"), deferred: count("deferred"), total: segs.length,
    canEditTask: state.rec.state === "idle" && !state.review && !state.batchApplying,
    // 任务名只读时的原因: 草稿批次在批次前检查里改; 其余为录制状态或正在应用.
    taskLock: b.state === "draft" ? "草稿批次的任务名在批次前检查中修改"
      : state.batchApplying ? "正在应用任务名"
      : state.rec.state === "idle" && !state.review ? "" : "仅在待录制时可改",
    applying: state.batchApplying,
  };
}

function precheckView(state) {
  const b = state.batch;
  if (!b || b.state !== "draft") return null;
  const free = Math.min(state.disk.board, state.disk.local);
  return {
    disk: { board: state.disk.board, local: state.disk.local, segs: Math.floor(free / state.disk.perSegGb), low: state.disk.low },
    old: state.oldBatch.pending > 0 ? { name: state.oldBatch.name, pending: state.oldBatch.pending } : null,
    task: b.task, target: b.target, meta: b.meta || {},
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
  if (state.review && state.review.result === "saved" && !state.review.missingTopics.length) return { text: "待录制 · 上一段已保存", tone: "success" };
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

function bannersView(state) {
  const out = [];
  if (state.orphan) {
    out.push(state.orphan.takeover
      ? { id: "orphan", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 不是本页发起的.`, next: "先确认并保存这段录制, 再继续.", actions: [{ act: "cmd", cmd: "orphan_stop", label: "停止并保存这段录制", confirm: true }] }
      : { id: "orphan", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${state.orphan.id}, 页面无法接管.`, next: "请在板端停止并确认保存结果, 完成后刷新状态.", actions: [{ act: "cmd", cmd: "orphan_refresh", label: "已在板端处理, 刷新状态" }] });
  }
  if (state.rec.state === "unknown" && state.rec.wasRecording) {
    out.push({ id: "recunknown", level: "warn", object: "录制状态", problem: "超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制.", next: "检查机器人网线与连接. 恢复后读取状态再决定, 不要重启采集." });
  }
  if (state.inputFault) {
    const ms = now() - state.inputFault.at + 300;
    out.push({ id: "input", level: "error", object: `${DEVICES[state.device]} ${CHANNELS[state.inputFault.ch]}`, problem: `输入已中断${state.teleop !== "standby" ? ", 该路目标保持并停止跟随" : ""}.`, liveAge: true, ageMs: ms,
      next: recordingLike(state) ? "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾." : "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则复原.",
      actions: recordingLike(state) ? [{ act: "ui", ui: "mark-open", label: "标记异常" }] : [] });
  }
  if (!state.publish) {
    out.push({ id: "publish", level: "warn", object: "发布许可", problem: "已关闭, 目标不会发给机器人. 预览, 计时, 录制照常.", next: "需要机器人跟随时打开发布许可.", actions: [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可" }] });
  }
  if (state.aux.dj06 === "disconnected") {
    out.push({ id: "dj06", level: "warn", object: "DJ06", problem: "连接断开. 页面按钮和键盘快捷键仍可用.", next: recordingLike(state) ? "如有进行中的录制, 先用页面停止并保存, 再重连设备." : "重连设备后重启遥操 (设置页)." });
  }
  if (state.disk.low) {
    out.push({ id: "disk", level: "warn", object: "板端磁盘", problem: `剩余空间低 (${state.disk.board} GB, 约可再录 ${Math.floor(state.disk.board / state.disk.perSegGb)} 段). 空间不足会导致保存不完整.`, next: "先去数据页回传并清理, 再继续采集.", actions: [{ act: "nav-closed", label: "去数据页清理", target: "数据页" }] });
  }
  return out;
}

function reviewView(state) {
  const r = state.review;
  if (!r) return null;
  let error = null;
  if (r.result === "incomplete") error = { title: "保存不完整", reason: "写盘时 EGO 视频流中断, counts_final 为 false.", advice: "数据保留在板端, 默认不直接使用. 检查 EGO 连接与磁盘空间后, 建议标记需重采." };
  else if (r.missingTopics.length) error = { title: "缺失话题", reason: `已保存, 但缺少 ${r.missingTopics.join(", ")}.`, advice: "检查推理是否开始, 发布许可是否开启, 输入与 DDS. 该段通常需要重采." };
  // 停录不会停止跟随: 机器人还在跟随时, 验收卡顶部提示建议复原 (不强制, 不锁定验收操作).
  let restore = null;
  if (state.teleop !== "standby") {
    const busy = state.teleop === "restoring" || !!state.pending.restore;
    const g = guard(state, "restore");
    restore = { busy, enabled: !busy && !(g && g.hard), keys: keysOf(state, "restore") };
  }
  const pending = ["accept", "defer", "redo"].find((cmd) => state.pending[cmd]) || null;
  return { ...r, error, restore, pending, durationText: mmss(r.duration), wearers: WEARERS, wearerDefault: state.lastWearer, calibWord: state.device === "pico" ? "在头显内校准" : "标定" };
}

function wizardView(state) {
  const w = state.wizard;
  if (!w) return null;
  const r = state.rec.state;
  const s1 = r === "idle" && !state.review && !state.pending.record_start && state.teleop === "standby";
  let s1Text = "已确认: 没有进行中或待完成的录制, 末段结果已记录.";
  if (recordingLike(state) || r === "starting") s1Text = "仍在录制. 请先停止并保存, 再复原 (可用一键收尾).";
  else if (r === "saving") s1Text = "正在保存, 等待最终结果…";
  else if (state.review) s1Text = "上一段尚未验收. 请先确认或选择稍后补记.";
  else if (state.teleop !== "standby") s1Text = "机器人仍在跟随. 请先复原.";
  const segs = state.batch ? state.batch.segments : [];
  const by = (k, v) => segs.filter((x) => x[k] === v).length;
  return {
    step1: { pass: s1, text: s1Text, wrapUp: recordingLike(state) },
    robotSupported: w.robotSupported,
    exited: w.exited, exiting: !!state.pending.exit_teleop,
    boardClosed: w.boardClosed,
    summary: {
      batch: state.batch ? state.batch.name : w.batchName,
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
  return {
    mode: m,
    checks,
    passCount: checks.filter((c) => c.pass).length,
    focusPreview: m === "not_ready" && firstFail && firstFail.id === "preview",
    batch: batchView(state),
    precheck: precheckView(state),
    beats: beatsView(state),
    seg: state.seg ? { seq: state.seg.seq, trial: state.seg.trial, sessionId: state.rec.sessionId } : null,
    recUnknown: state.rec.state === "unknown" && state.rec.wasRecording,
    resultUnknown: state.resultUnknown,
    review: reviewView(state),
    banners: bannersView(state),
    statusbar: statusbarView(state),
    telemetry: telemetryView(state),
    preview: {
      human: state.deviceState === "connected",
      robotFollow: state.teleop === "following",
      heldCh: state.inputFault ? state.inputFault.ch : null,
      publishOff: !state.publish,
      device: state.device ? DEVICES[state.device] : null,
    },
    log: state.log.map((e) => ({ time: clock(e.t), who: e.who, text: e.text, level: e.level })),
    more: {
      wrap_up: guard(state, "wrap_up"), recalibrate: guard(state, "calib_open"), change_wearer: guard(state, "change_wearer"),
      recalibLabel: state.device === "pico" ? "重新校准 (头显内)" : "重新标定",
    },
    restoreNote: RESTORE_NOTE,
    markEnabled: !guard(state, "mark"),
    markTags: MARK_TAGS,
    calib: state.calib ? { ...state.calib } : null,
    wizard: wizardView(state),
    endBatch: guard(state, "end_batch"),
    demo: { ...state.demo, robotLink: state.robotLink, inputFault: !!state.inputFault, dj06: state.aux.dj06 === "connected", diskLow: state.disk.low, device: state.device },
    wearers: WEARERS,
    lastWearer: state.lastWearer,
  };
}
