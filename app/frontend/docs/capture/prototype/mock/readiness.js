import { BOARD_SESSIONS, DEVICES, RESTORE_NOTE, ROBOT_CONTROL_ACTIONS } from "./config.js";
import { taskById } from "./tasks.js";
import { keysOf, recordingLike } from "./teleop-state.js";

// 板端 4 个 screen 会话状态视图 (与生产 BoardServiceView 对齐).
export function boardServicesView(state) {
  const bs = state.boardServices;
  const r = state.rec.state;
  const probeConnected = state.robotLink && r !== "unknown";
  const sessions = BOARD_SESSIONS.map((s) => ({ name: s.name, label: s.label, alive: !!bs.sessions[s.name] }));

  let startReason = null;
  if (bs.busyAction) startReason = "板端服务操作正在进行, 请等待完成";
  else if (state.robotControlBusyAction) startReason = "板端使能操作正在进行, 请等待完成";
  else if (recordingLike(state) || r === "starting" || r === "saving" || state.seg || state.orphan) startReason = "录制或保存期间不可启动板端服务";
  else if (probeConnected) startReason = "已连接到板端录制服务, 无需重复启动";
  else if (bs.state === "running") startReason = "4 个板端 screen 会话已在运行, 拒绝重复启动";
  else if (bs.state === "partial") startReason = "检测到残留板端 screen 会话, 拒绝重复启动; 请先停止板端服务";
  else if (bs.state === "unknown") startReason = "板端 SSH/screen 状态未知, 请先点击重新检查";

  const stopReason = boardStopReason(state);

  return {
    state: bs.state,
    sessions,
    busy: !!bs.busyAction,
    busyAction: bs.busyAction,
    canStart: !startReason,
    startReason,
    canStop: !stopReason,
    stopReason,
    message: bs.message,
    robotHost: bs.robotHost,
    robotUser: bs.robotUser,
    requiresPassword: bs.requiresPassword,
    defaultEgo: bs.defaultEgo,
    lastResult: bs.lastResult ? { ...bs.lastResult } : null,
  };
}

// 按钮、命令入口与真正停止前共用同一安全核对. standby 只表示目标站姿.
export function boardStopReason(state, { ignoreBusy = false } = {}) {
  const bs = state.boardServices;
  const r = state.rec.state;
  const idle = state.robotLink && r === "idle";
  if (bs.busyAction && !ignoreBusy) return "板端服务操作正在进行, 请等待完成";
  if (state.robotControlBusyAction) return "板端控制操作正在进行, 请等待完成";
  if (["connecting", "connected"].includes(state.deviceState) || state.pending.select_device || state.pending.exit_teleop || state.batchApplying) return "请先在结束批次向导中退出本机遥操";
  if (recordingLike(state) || ["starting", "recording", "saving"].includes(r) || state.seg || state.orphan || state.pending.record_start) return "录制或保存期间不可停止板端服务";
  if (state.review) return "上一段尚未验收, 请先完成验收";
  if (state.teleop !== "standby") return "遥操仍在跟随或复原, 请先复原并退出遥操";
  const captureExited = bs.state !== "unknown" && bs.sessions.capture_session === false;
  if (!idle && !captureExited) return "无法确认板端空闲, 请重新检查录制状态与采集会话";
  if (bs.state === "stopped" && !idle) return "当前未发现运行中的板端会话";
  return null;
}

// PICO XRoboToolkit PC Service 视图 (选择 PICO 时随输入设备项展示).
export function picoServiceView(state) {
  if (state.device !== "pico") return null;
  const ps = state.picoService;
  const busy = !!ps.busyAction || ps.state === "starting";
  const canStart = !busy && !state.batchApplying && ps.state !== "not_installed";
  const startReason = ps.state === "not_installed"
    ? "本机未安装 XRoboToolkit PC Service"
    : busy
      ? "PC Service 操作正在进行"
      : null;
  return {
    state: ps.state,
    busy,
    busyAction: ps.busyAction,
    managedByApp: ps.managedByApp,
    pcServerIps: [...ps.pcServerIps],
    message: ps.message,
    logPath: ps.logPath,
    canStart,
    startReason,
  };
}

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
  item.hint = "请在上方任务栏为本批次选择任务; 只想体验一遍采集流程时, 可不绑定任务, 只录一段.";
  item.actions = [{ act: "cmd", cmd: "trial_select", label: "体验一段 (不绑定任务)" }];
  return item;
}

// ---------- 就绪: 准备清单 (4.4.2) ----------
// 生产代码: 网页使能与板端人工使能均须现场目视核对并勾选人工确认才能通过第 3 项.
export function robotPass(state) {
  return (state.robotMode === "web" || state.robotMode === "board") && state.robotReady;
}

export function checklist(state) {
  const dev = state.device ? DEVICES[state.device] : null;
  const bs = boardServicesView(state);
  const ps = picoServiceView(state);
  const devOk = state.deviceState === "connected"
    && (state.device !== "pico" || (state.picoHands && ps?.state === "running"))
    && !state.inputFault;
  const items = [taskItem(state)];

  // 第 2 项: 机器人链路与录制服务 + 板端服务管理面板 (故障详情与会话状态说明写入底部"最近操作").
  const startingOrStopping = bs.busyAction === "start" || bs.busyAction === "stop";
  const linkOk = !startingOrStopping && state.robotLink && state.rec.state !== "unknown";
  items.push({
    id: "link", no: 2, name: "机器人链路与录制服务", method: "自动", pass: linkOk,
    summary: linkOk ? "已读到录制状态: 待录制" : "",
    boardServices: bs,
  });

  // 第 3 项: 机器人使能 (网页分步下发 Trigger + 现场人工确认 / 板端人工使能 + 确认).
  const mode = state.robotMode;
  const robotOk = robotPass(state);
  const busyAct = state.robotControlBusyAction;
  const busyNormal = busyAct === "enable" || busyAct === "reset" || busyAct === "start_inference";
  const controls = mode === "web"
    ? ROBOT_CONTROL_ACTIONS.map((spec) => {
      const isStopGroup = spec.group !== "normal";
      const busyThis = busyAct === spec.id;
      let reason = null;
      if (!linkOk && !isStopGroup) reason = "请先确认机器人链路已连接";
      else if (busyThis) reason = "正在执行";
      else if (!isStopGroup && startingOrStopping) reason = "板端服务正在启停, 请等待结果";
      else if (!isStopGroup && busyNormal) reason = "上一个板端操作尚未完成";
      else if (!isStopGroup && (state.rec.state !== "idle" || !!state.review)) reason = "录制或待验收期间不可执行";
      return {
        action: spec.id, label: spec.label, group: spec.group,
        enabled: !reason, busy: busyThis, reason,
      };
    })
    : [];
  items.push({
    id: "robot", no: 3, name: "机器人使能", method: "选择 + 确认", pass: robotOk,
    summary: robotOk ? (mode === "web" ? "网页分步已下发, 已人工确认" : "板端已使能, 已人工确认") : "",
    enableSelect: {
      value: mode, ok: robotOk, busy: !!busyAct, busyAction: busyAct,
      locked: state.rec.state !== "idle" || !!state.review || !!busyAct,
      lockReason: "仅在待录制且无进行中的板端操作时可更换使能方式",
      controls,
    },
    check: mode === "web" || mode === "board"
      ? { field: "robotReady", label: "已使能, 双手已回零, 推理中, 站姿正常, 周围无人", checked: state.robotReady, disabled: !!busyAct }
      : null,
    hint: mode === "web"
      ? "按真机顺序执行: 使能并回零双手 → 复位关节 → 开始推理. 服务回执记录在下方最近操作 (非实时状态), 不等于急停; 完成后请现场目视核对再勾选确认."
      : mode === "board"
        ? "请向板端操作员确认口令后勾选. 链路重连, 遥操重启或长时间暂停后自动取消勾选, 需重新确认."
        : "",
  });

  // 第 4 项: 输入设备 + PICO PC Service 面板 + 辅助设备 (故障与过渡详情写入底部"最近操作").
  items.push({
    id: "device", no: 4, name: "输入设备", method: "选择 + 自动", pass: devOk,
    summary: devOk ? `${dev} 已连接, 三路数据有效` : "",
    deviceSelect: { value: state.device, state: state.deviceState, ok: devOk, locked: state.rec.state !== "idle" || !!state.review || state.teleop !== "standby", lockReason: "仅在待录制且目标处于站姿时可更换设备" },
    picoService: ps,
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
      calibItem.hint = "尚未标定. 标定前页面会自动让目标复原.";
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
  const stance = state.teleop === "standby" || state.segmentActive;
  const pubOk = state.publish && stance;
  const pubItem = {
    id: "publish", no: 7, name: "发布许可与站姿", method: "自动", pass: pubOk,
    summary: pubOk ? (state.teleop === "standby" ? "发布许可已开, 目标处于站姿" : "发布许可已开 (跟随开始后不检查站姿)") : "",
  };
  if (!state.publish) {
    pubItem.actions = [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可", primary: true, keys: [{ dev: "键盘", key: "E" }] }];
  } else if (!stance) {
    pubItem.actions = [{
      act: "cmd", cmd: "restore",
      label: state.teleop === "restoring" ? "复原中…" : "复原",
      keys: keysOf(state, "restore"),
      title: RESTORE_NOTE,
      busy: state.teleop === "restoring",
    }];
  }
  items.push(pubItem);
  return items;
}
export const allPass = (state) => checklist(state).every((c) => c.pass);
