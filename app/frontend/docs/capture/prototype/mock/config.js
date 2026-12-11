// 演示用时长 (毫秒). 与真实值不同的已在注释中写明.
export const T = {
  ack: 300, // 命令回执
  startConfirm: 1200, // starting → recording
  resultUnknown: 5000, // 实际为 45 秒
  transition: 2000 + 300, // 身体过渡 2000 ms + 余量 (双手 300 ms 在其内)
  saving: 2500,
  connect: 1000,
  enable: 1600, // 网页下发使能 → 读回已使能, 推理中
  robotControl: 1100, // 板端 Trigger 服务调用回执
  boardCheck: 700, // SSH 检查 4 个 screen 会话
  boardStart: 2200, // 启动板端 4 个 screen 会话
  boardStop: 1400, // 停止板端 screen 会话
  picoStart: 1500, // 拉起 XRoboToolkit PC Service
  picoCheck: 600, // 检查 PICO PC Service
  picoHands: 2500,
  batchStart: 900,
  teleopRestart: 2600,
  exitTeleop: 1500,
  refresh: 800,
  calibTick: 500, // 倒计时每秒, 演示中缩短为 0.5 秒
  calibCollect: 4000,
  calibWait: 1500,
};

export const DEVICES = { pnlink: "PN-Link", pico: "PICO" };
export const CHANNELS = { body: "身体", left: "左手", right: "右手" };
export const WEARERS = ["张三", "李四", "王五", "赵六"];
// 如实表达边界 (Part IV 4.1): 复原, 发布许可旁标明不等于停机. 各处复原入口共用同一句.
export const RESTORE_NOTE = "复原只让目标回站姿, 不等于停机. 紧急情况请用板端手柄.";
export const MARK_TAGS =["抖动", "输入超时", "手滑", "机器人异常", "其他"];

// 单段采集流程各步骤在各设备上的按键 (4.4.4). 按钮上只显示键盘与当前设备.
export const KEYS = {
  record_start: { keyboard: "B", dj06: "右滑", xbox: "B", pico: "右 B" },
  follow: { keyboard: "A", dj06: "实体 A", xbox: "A", pico: "右 A" },
  restore: { keyboard: "X", dj06: "实体 B 短按", xbox: "X", pico: "左 X" },
  stop_save: { keyboard: "S", dj06: "左滑", xbox: "Y", pico: "左 Y" },
};
export const AUX_NAMES = { dj06: "DJ06", xbox: "Xbox", pico: "PICO 手柄" };

// 板端 4 个 screen 会话名称与展示标签 (Statusbar + 准备清单 #2 + 结束批次向导 #4).
export const BOARD_SESSIONS = [
  { name: "inference_session", label: "推理 (WBC)" },
  { name: "joy_session", label: "手柄" },
  { name: "dexhand_session", label: "灵巧手" },
  { name: "capture_session", label: "录制采集" },
];

// 网页分步使能白名单 Trigger 动作 (与 app/backend/src/rp_app/robotlink/control.py 对齐).
export const ROBOT_CONTROL_ACTIONS = [
  {
    id: "enable",
    label: "使能并回零双手",
    group: "normal",
    requiresConfirm: true,
    confirmTitle: "使能并回零双手",
    confirmText: "将依次调用板端使能与左右手回零服务. 请确认机器人已可靠支撑, 周围无人且急停有人看守. 服务返回成功仅代表已受理, 请现场观察双手回零完成.",
    confirmLabel: "确认使能",
    successMsg: "使能服务已受理, 已发送双手回零; 服务返回成功不代表动作已完成, 请现场观察",
  },
  {
    id: "reset",
    label: "复位关节",
    group: "normal",
    requiresConfirm: true,
    confirmTitle: "复位关节",
    confirmText: "将调用板端关节复位服务 (不是遥操的复原). 请确认机器人已支撑且周围无人, 现场观察复位完成.",
    confirmLabel: "确认复位",
    successMsg: "复位服务已受理; 不代表动作已完成, 请现场观察",
  },
  {
    id: "start_inference",
    label: "开始推理",
    group: "normal",
    requiresConfirm: true,
    confirmTitle: "开始推理",
    confirmText: "将调用板端开始推理服务. 请确认双手回零与关节复位已现场观察完成, 周围无人.",
    confirmLabel: "确认开始推理",
    successMsg: "开始推理服务已受理; 请现场核对站姿与推理状态后勾选确认",
  },
  {
    id: "stop_inference",
    label: "停止推理",
    group: "stop",
    requiresConfirm: false,
    confirmTitle: "停止推理",
    confirmText: "将停止板端策略推理 (不等于失能, 不等于急停).",
    confirmLabel: "确认停止推理",
    successMsg: "停止推理服务已受理 (仅停策略, 未失能)",
  },
  {
    id: "disable",
    label: "电机失能",
    group: "stop",
    requiresConfirm: true,
    confirmTitle: "电机失能",
    confirmText: "失能会使电机卸力, 机器人可能失去支撑力. 请先确认吊架或人工已稳固支撑机器人. 软件按钮不等于急停.",
    confirmLabel: "确认失能",
    successMsg: "电机失能服务已受理",
  },
];
export const ROBOT_CONTROL_BY_ID = Object.fromEntries(ROBOT_CONTROL_ACTIONS.map((a) => [a.id, a]));
