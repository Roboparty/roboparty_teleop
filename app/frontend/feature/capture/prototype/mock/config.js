// 演示用时长 (毫秒). 与真实值不同的已在注释中写明.
export const T = {
  ack: 300, // 命令回执
  startConfirm: 1200, // starting → recording
  resultUnknown: 5000, // 实际为 45 秒
  transition: 2000 + 300, // 身体过渡 2000 ms + 余量 (双手 300 ms 在其内)
  saving: 2500,
  connect: 1000,
  enable: 1600, // 网页下发使能 → 读回已使能, 推理中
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
