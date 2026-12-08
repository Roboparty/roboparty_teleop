import { CHANNELS, DEVICES, RESTORE_NOTE } from "./config.js";
import { taskById } from "./tasks.js";
import { keysOf, recordingLike } from "./teleop-state.js";

// 第 1 项 任务: 为本批次绑定下发任务, 或选择体验一段 (不绑定任务). 不阻塞后面几项, 硬件可以先准备.
// 选择任务的控件只有批次条的下拉; 这里只写明去哪里选, 并提供"体验一段".
function taskItem(state) {
  const b = state.batch;
  const item = { id: "task", no: 1, name: "任务", method: "选择", pass: !!(b && (b.taskId || b.trial)) };
  if (!b) { item.blocked = "正在创建批次…"; return item; }
  const draft = b.state === "draft";
  if (b.trial) {
    item.summary = `体验一段 · ${b.task}`;
    item.hint = draft
      ? "不绑定任务, 只录一段, 跳过批次前检查. 录制数据照常进入待回传."
      : "体验批次只录一段, 验收后结束体验.";
    if (draft) item.actions = [{ act: "cmd", cmd: "trial_cancel", label: "改为选择任务" }];
    return item;
  }
  if (b.taskId) {
    const t = taskById(state, b.taskId);
    item.summary = t ? `${t.name} · 累计 ${t.done} / ${t.target} 段` : b.task;
    item.hint = draft ? "开始本批次前可在任务栏改选; 开始后本批次与该任务绑定, 不可更换." : "本批次已绑定该任务, 不可更换.";
    return item;
  }
  item.problem = { text: "请在上方任务栏为本批次选择任务." };
  item.hint = "只想体验一遍采集流程时, 可不绑定任务, 只录一段.";
  item.actions = [{ act: "cmd", cmd: "trial_select", label: "体验一段 (不绑定任务)" }];
  return item;
}

// ---------- 就绪: 准备清单 (4.4.2) ----------
export function robotPass(state) {
  return state.robotMode === "web" ? state.robotEnable === "enabled" : state.robotMode === "board" && state.robotReady;
}

export function checklist(state) {
  const dev = state.device ? DEVICES[state.device] : null;
  const devOk = state.deviceState === "connected" && (state.device !== "pico" || state.picoHands) && !state.inputFault;
  const items = [taskItem(state)];
  const linkOk = state.robotLink && state.rec.state !== "unknown";
  items.push({
    id: "link", no: 2, name: "机器人链路与录制服务", method: "自动", pass: linkOk,
    summary: linkOk ? "已读到录制状态: 待录制" : "",
    problem: linkOk ? null : { object: "机器人", text: "未连接到机器人. 请检查网线, 然后查看诊断." },
    actions: linkOk ? [] : [{ act: "nav-closed", label: "查看诊断", target: "设置页" }],
  });
  const mode = state.robotMode;
  const robotOk = robotPass(state);
  items.push({
    id: "robot", no: 3, name: "机器人使能", method: "选择 + 确认", pass: robotOk,
    summary: robotOk ? (mode === "web" ? "网页已使能, 推理中" : "板端已使能, 已人工确认") : "",
    enableSelect: {
      value: mode, state: state.robotEnable, ok: robotOk, busy: state.robotEnable === "enabling" || !!state.pending.robot_enable,
      locked: state.rec.state !== "idle" || !!state.review || state.robotEnable === "enabling", lockReason: "仅在待录制时可更换使能方式",
    },
    check: mode === "board" ? { field: "robotReady", label: "板端已使能, 推理中, 站姿正常, 周围无人", checked: state.robotReady } : null,
    hint: mode === "web" ? (state.robotEnable === "enabled" ? "已读回: 已使能, 推理中. 链路重连后会重新读取." : "下发前请确认机器人站姿正常, 周围无人.")
      : mode === "board" ? "请向板端操作员确认. 链路重连, 长时间暂停后自动取消勾选, 需重新确认." : "",
  });
  let devProblem = null;
  if (!state.device) devProblem = { text: "请选择本批次使用的输入设备." };
  else if (state.deviceState === "connecting") devProblem = { text: `正在连接 ${dev}…`, processing: true };
  else if (state.device === "pico" && !state.picoHands) devProblem = { object: "PICO", text: "左手, 右手无数据. 请在头显内完成校准并点击 Send." };
  else if (state.inputFault) devProblem = { object: `${dev} ${CHANNELS[state.inputFault.ch]}`, text: "输入已中断. 请检查设备连接." };
  items.push({
    id: "device", no: 4, name: "输入设备", method: "选择 + 自动", pass: devOk,
    summary: devOk ? `${dev} 已连接, 三路数据有效` : "",
    problem: devProblem,
    deviceSelect: { value: state.device, state: state.deviceState, ok: devOk, locked: state.rec.state !== "idle" || !!state.review || state.teleop !== "standby", lockReason: "仅在待录制且目标处于站姿时可更换设备" },
    aux: [
      { name: "DJ06", state: state.aux.dj06 },
      { name: "Xbox", state: state.aux.xbox },
    ],
  });
  const calibItem = { id: "calib", no: 5, name: "标定", method: state.device === "pico" ? "人工" : "引导", pass: state.calibrated };
  if (!devOk && !state.calibrated) {
    calibItem.blocked = "请先连接输入设备";
  } else if (state.device === "pico") {
    calibItem.summary = state.calibrated ? "已在头显内校准" : "";
    calibItem.check = { field: "calibrated", label: "已在头显内校准", checked: state.calibrated };
  } else {
    calibItem.summary = state.calibrated ? "PN-Link 标定完成" : "";
    if (!state.calibrated) {
      calibItem.problem = { text: "尚未标定. 标定前页面会自动让目标复原." };
      calibItem.actions = [{ act: "cmd", cmd: "calib_open", label: "开始标定", primary: true, keys: [{ dev: "键盘", key: "C" }] }];
    } else {
      calibItem.actions = [{ act: "cmd", cmd: "calib_open", label: "重新标定", keys: [{ dev: "键盘", key: "C" }] }];
      calibItem.hint = "开始重新标定后原标定作废, 完成后需重新核对预览.";
    }
  }
  items.push(calibItem);
  const previewItem = { id: "preview", no: 6, name: "预览核对", method: "人工", pass: state.previewOk };
  if (!state.calibrated && !state.previewOk) previewItem.blocked = "请先完成标定";
  else {
    previewItem.summary = state.previewOk ? "预览正常" : "";
    previewItem.check = { field: "previewOk", label: "预览正常", checked: state.previewOk };
    previewItem.hint = "缓慢活动身体和双手, 在实时预览中确认人体与目标对应且无明显抖动. 出现扭曲请重新标定.";
    if (!state.previewOk) previewItem.actions = [{ act: "ui", ui: "float-open", label: "放大查看预览" }];
  }
  items.push(previewItem);
  // 站姿只在开始跟随前检查; 一段从跟随起算, 之后 (开录前, 录制中) 不在站姿是正常状态, 不算失效.
  const inSegment = state.teleop !== "standby" || recordingLike(state) || state.rec.state === "starting" || state.rec.state === "saving";
  const stance = state.teleop === "standby" || inSegment;
  const pubOk = state.publish && stance;
  const pubItem = {
    id: "publish", no: 7, name: "发布许可与站姿", method: "自动", pass: pubOk,
    summary: pubOk ? (state.teleop === "standby" ? "发布许可已开, 目标处于站姿" : "发布许可已开 (跟随开始后不检查站姿)") : "",
  };
  if (!state.publish) {
    pubItem.problem = { object: "发布许可", text: "已关闭. 请打开发布许可." };
    pubItem.actions = [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可", primary: true, keys: [{ dev: "键盘", key: "E" }] }];
  } else if (!stance) {
    pubItem.problem = { object: "目标", text: state.teleop === "restoring" ? "正在复原…" : "不在站姿." };
    if (state.teleop !== "restoring") {
      pubItem.actions = [{ act: "cmd", cmd: "restore", label: "复原", keys: keysOf(state, "restore") }];
      pubItem.hint = RESTORE_NOTE;
    }
  }
  items.push(pubItem);
  return items;
}
export const allPass = (state) => checklist(state).every((c) => c.pass);
