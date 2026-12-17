import { saveIssue } from "./recording.js";
import { trialTaskName } from "./tasks.js";
import { batchName, now, sessionId } from "./time.js";

// ---------- 场景预设 ----------
function seedSegments(n) {
  const out = [];
  const base = now() - 60 * 60 * 1000;
  const statuses = ["accepted", "redo", "accepted", "deferred", "accepted", "accepted"];
  for (let i = 0; i < n; i++) {
    out.push({ seq: i + 1, id: sessionId(base + i * 6 * 60 * 1000), trial: i === 0, result: "saved", missing: 0, status: statuses[i % statuses.length], completion: statuses[i % statuses.length] === "redo" ? "失败" : "成功", wearer: "张三" });
  }
  return out;
}
function seedLog(state, entries) {
  const t = now();
  entries.forEach(([ago, who, text, level = "info"]) => state.log.push({ t: t - ago * 1000, who, text, level }));
}
// 已开始 (或草稿已选好) 的批次: 默认绑定 pick_cup (此前各批次累计 24 / 60 段), 本批次计划 20 段.
function batchOf(state, { segments = [], status = "open" } = {}) {
  state.teleopTask = status === "open" ? "pick_cup" : "teleop";
  return { name: batchName(), task: "pick_cup", taskId: "t-pick-cup", trial: false, target: 20, state: status, wearer: "张三", segments };
}
function trialBatchOf(state, status = "open") {
  const task = trialTaskName(new Date(now() - 5 * 60 * 1000));
  state.teleopTask = status === "open" ? task : "teleop";
  return { name: batchName(), task, taskId: null, trial: true, target: 1, state: status, wearer: "张三", segments: [] };
}
function readyBase(state) {
  state.robotMode = "board"; state.robotReady = true; state.device = "pnlink"; state.deviceState = "connected"; state.calibrated = true; state.previewOk = true;
}

const PRESETS = {
  initial: { label: "未就绪 · 初次进入 (未选任务)", apply() {} },
  boardStopped: { label: "未就绪 · 板端服务未启动", apply(state) {
    state.batch = batchOf(state, { status: "draft" });
    state.robotLink = false;
    state.rec.state = "unknown";
    state.boardServices.state = "stopped";
    state.boardServices.sessions = { inference_session: false, joy_session: false, dexhand_session: false, capture_session: false };
    state.log = [];
    seedLog(state, [[18, "操作员 (页面)", "为本批次选择任务 pick_cup"]]);
  } },
  webEnable: { label: "未就绪 · 网页分步使能", apply(state) {
    state.batch = batchOf(state, { status: "draft" });
    state.robotMode = "web";
    state.robotReady = false;
    state.log = [];
    seedLog(state, [[10, "操作员 (页面)", "选择使能方式: 网页使能"], [22, "操作员 (页面)", "为本批次选择任务 pick_cup"]]);
  } },
  picoStopped: { label: "未就绪 · PICO PC Service 未运行", apply(state) {
    state.batch = batchOf(state, { status: "draft" });
    state.robotMode = "board";
    state.robotReady = true;
    state.device = "pico";
    state.deviceState = "none";
    state.picoService.state = "stopped";
    state.picoService.message = "XRoboToolkit PC Service 当前未运行, 点击「启动 PC Service」可由应用拉起.";
    state.log = [];
    seedLog(state, [[15, "操作员 (页面)", "选择输入设备 PICO"], [30, "操作员 (页面)", "为本批次选择任务 pick_cup"]]);
  } },
  verify: { label: "未就绪 · 待核对预览", apply(state) { readyBase(state); state.previewOk = false; state.log = []; seedLog(state, [[12, "系统", "标定完成", "ok"], [40, "操作员 (页面)", "开始标定"], [58, "操作员 (页面)", "选择输入设备 PN-Link"]]); } },
  draft: { label: "就绪 · 批次前检查 (已选任务)", apply(state) { readyBase(state); state.batch = batchOf(state, { status: "draft" }); state.log = []; seedLog(state, [[14, "操作员 (页面)", "为本批次选择任务 pick_cup"], [35, "系统", "标定完成", "ok"], [52, "操作员 (页面)", "开始标定"], [64, "操作员 (页面)", "选择输入设备 PN-Link"], [88, "系统", "链路重连, 已取消\"板端人工使能\"确认", "warn"], [131, "系统", "录制状态超过 3 秒未更新", "error"]]); } },
  trial: { label: "就绪 · 体验一段 (不绑定任务)", apply(state) {
    readyBase(state);
    state.batch = trialBatchOf(state, "draft");
    seedLog(state, [[8, "操作员 (页面)", `体验一段, 不绑定任务 (任务名 ${state.batch.task})`], [35, "系统", "标定完成", "ok"], [52, "操作员 (页面)", "开始标定"], [64, "操作员 (页面)", "选择输入设备 PN-Link"]]);
  } },
  ready: { label: "就绪 · 可开始跟随 (已采 4 段)", apply(state) {
    readyBase(state);
    state.batch = batchOf(state, { segments: seedSegments(4) });
    seedLog(state, [[40, "操作员 (页面)", "确认第 4 段", "ok"], [75, "系统", "录制已保存", "ok"], [80, "穿戴者 (DJ06)", "停止并保存"], [96, "穿戴者 (DJ06)", "复原"], [118, "操作员 (页面)", "标记异常: 抖动 (录制内 00:47)", "warn"], [150, "穿戴者 (DJ06)", "开始录制"], [158, "穿戴者 (DJ06)", "开始跟随"], [210, "操作员 (页面)", "第 3 段稍后补记"], [262, "系统", "DJ06 连接断开", "warn"], [270, "系统", "DJ06 已重连", "ok"]]);
  } },
  following: { label: "采集中 · 已跟随, 待开始录制", apply(state) {
    PRESETS.ready.apply(state);
    state.teleop = "following"; state.followAt = now() - 20000;
    state.log = [];
    seedLog(state, [[20, "穿戴者 (DJ06)", "开始跟随"], [90, "操作员 (页面)", "确认第 4 段", "ok"], [118, "系统", "录制已保存", "ok"], [123, "穿戴者 (DJ06)", "停止并保存"]]);
  } },
  capturing: { label: "采集中 · 正在跟随, 执行任务", apply(state) {
    PRESETS.ready.apply(state);
    const t0 = now() - 42000;
    state.seg = { seq: 5, trial: false, followed: true, marks: [], startedAt: t0, origin: "穿戴者 (DJ06)" };
    state.rec = { state: "recording", startedAt: t0, frozenAt: 0, wasRecording: true, sessionId: sessionId(t0) };
    state.teleop = "following"; state.followAt = t0 - 8000;
    state.log = [];
    seedLog(state, [[42, "穿戴者 (DJ06)", "开始录制"], [50, "穿戴者 (DJ06)", "开始跟随"], [90, "操作员 (页面)", "确认第 4 段", "ok"], [118, "系统", "录制已保存", "ok"], [123, "穿戴者 (DJ06)", "停止并保存"], [190, "系统", "PN-Link 右手输入中断", "error"], [201, "系统", "输入已恢复, 需要重新跟随", "ok"]]);
  } },
  review: { label: "待验收 · 已保存 (首段试采)", apply(state) {
    readyBase(state);
    state.batch = batchOf(state);
    const id = sessionId(now() - 70000);
    state.review = { seq: 1, trial: true, sessionId: id, path: `/home/rp/recordings/${id}`, duration: 63.4, result: "saved", countsFinal: true, missingTopics: [], device: "PN-Link", batch: state.batch.name, task: "pick_cup", marks: [{ tag: "抖动", at: "00:31", note: "" }], origin: "穿戴者 (DJ06)", opened: true };
    seedLog(state, [[1, "系统", "首段试采: 建议先去数据页回传并回放首段, 确认质检无误再继续正式采集", "info"], [3, "系统", "录制已保存", "ok"], [6, "穿戴者 (DJ06)", "停止并保存"], [9, "穿戴者 (DJ06)", "复原 — 正在回到站姿 (复原只让目标回站姿, 不等于停机. 紧急情况请用板端手柄.)"], [33, "操作员 (页面)", "标记异常: 抖动 (录制内 00:31)", "warn"], [64, "穿戴者 (DJ06)", "开始录制"], [72, "穿戴者 (DJ06)", "开始跟随"], [98, "操作员 (页面)", `开始本批次 ${state.batch.name}, 绑定任务 pick_cup`], [121, "系统", "标定完成", "ok"]]);
  } },
  reviewFollowing: { label: "待验收 · 仍在跟随 (首段试采)", apply(state) {
    PRESETS.review.apply(state);
    state.teleop = "following";
    state.followAt = now() - 60000;
    state.log = state.log.filter((e) => !e.text.startsWith("复原"));
    state.log.unshift({ t: now(), who: "系统", text: "机器人仍在跟随, 建议复原 (可按 X 或在右上角「更多」菜单复原). 复原只让目标回站姿, 不等于停机.", level: "warn" });
  } },
  trialReview: { label: "待验收 · 体验批次 (唯一一段)", apply(state) {
    PRESETS.review.apply(state);
    const b = trialBatchOf(state);
    state.batch = b;
    Object.assign(state.review, { batch: b.name, task: b.task, marks: [] });
    state.log = [];
    seedLog(state, [[3, "系统", "录制已保存", "ok"], [6, "穿戴者 (DJ06)", "停止并保存"], [9, "穿戴者 (DJ06)", "复原 — 正在回到站姿 (复原只让目标回站姿, 不等于停机. 紧急情况请用板端手柄.)"], [64, "穿戴者 (DJ06)", "开始录制"], [72, "穿戴者 (DJ06)", "开始跟随"], [98, "操作员 (页面)", `开始体验 ${b.name}, 任务 ${b.task} (只录一段)`]]);
  } },
  reviewBad: { label: "待验收 · 保存不完整", apply(state) {
    PRESETS.review.apply(state);
    state.batch.segments = seedSegments(4);
    Object.assign(state.review, { seq: 5, trial: false, result: "incomplete", countsFinal: false, marks: [] });
    state.log.shift(); // 第 5 段不是首段试采
    const issue = saveIssue("incomplete", []);
    Object.assign(state.log[0], { text: `${issue.title}: ${issue.reason} ${issue.advice}`, level: "error" });
  } },
};

export const presets = Object.entries(PRESETS).map(([id, p]) => ({ id, label: p.label }));

export function applyPreset(state, id) {
  const preset = Object.hasOwn(PRESETS, id) ? PRESETS[id] : PRESETS.initial;
  preset.apply(state);
  state.segmentActive = !!state.seg || !!state.review || state.teleop !== "standby";
  state.boardRecording = {
    state: state.rec.state === "unknown" ? "idle" : state.rec.state,
    startedAt: state.rec.startedAt, sessionId: state.rec.sessionId,
  };
}
