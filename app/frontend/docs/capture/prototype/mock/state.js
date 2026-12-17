import { now } from "./time.js";

export function initialState() {
  return {
    robotLink: true,
    // 板端 4 个 screen 会话状态 (与生产 BoardServiceView 对齐).
    boardServices: {
      state: "running", // running | partial | stopped | unknown
      sessions: {
        inference_session: true,
        joy_session: true,
        dexhand_session: true,
        capture_session: true,
      },
      busyAction: null, // null | "start" | "stop" | "check"
      message: "",
      robotHost: "192.168.137.250",
      robotUser: "robo",
      requiresPassword: true,
      defaultEgo: false,
      lastResult: null, // { action, label, status, message, logPath }
    },
    robotMode: null, // 使能方式: "web" 网页分步使能 | "board" 板端人工使能
    robotControlBusyAction: null, // null | "enable" | "reset" | "start_inference" | "stop_inference" | "disable"
    robotControlLast: null,
    robotReady: false, // 现场人工确认: 已使能, 双手已回零, 推理中, 站姿正常, 周围无人 (网页与板端使能均需确认)
    device: null, // "pnlink" | "pico"
    deviceState: "none", // none | connecting | connected | failed
    picoHands: false,
    // PICO XRoboToolkit PC Service 状态 (选择 PICO 时展示).
    picoService: {
      state: "running", // running | stopped | starting | failed | not_installed | unknown
      busyAction: null, // null | "start" | "check"
      managedByApp: false,
      pcServerIps: ["192.168.137.1", "10.0.12.18"],
      message: "",
      logPath: "/tmp/rp_app/pico_pc_service.log",
    },
    aux: { dj06: "connected", xbox: "none" },
    calibrated: false, // PN-Link 标定完成 / PICO 已在头显内校准
    previewOk: false,
    previewState: "live", // live | loading | failed | mock
    publish: true,
    teleop: "standby", // standby | following | restoring | hold
    followAt: 0,
    segmentActive: false, // 当前段从跟随开始, 验收处理后结束; 上一段遗留的跟随不算新段.
    inputFault: null, // { ch, at }
    rec: { state: "idle", startedAt: 0, stoppedAt: null, frozenAt: 0, wasRecording: false, sessionId: null },
    // 模拟板端事实独立于页面已确认状态, 用于开录超时后的核对.
    boardRecording: { state: "idle", startedAt: 0, sessionId: null },
    seg: null, // 进行中的段
    resultUnknown: false,
    // 批次: { name, state: draft | open, taskId, task, trial, target (本批次计划段数), wearer, segments }.
    // 进入页面即有草稿批次 (见 readiness-transitions.js 的 ensureBatch), 任务在准备清单第 1 步 / 批次条下拉中绑定.
    batch: null,
    // 云端下发的任务 (任务模块负责, 这里只用名称与进度): done 为此前各批次累计的有效段数.
    tasks: [
      { id: "t-pick-cup", name: "pick_cup", target: 60, done: 24 },
      { id: "t-place-tray", name: "place_tray", target: 40, done: 0 },
      { id: "t-pour-water", name: "pour_water", target: 30, done: 12 },
      { id: "t-open-drawer", name: "open_drawer", target: 20, done: 20 }, // 已采完: 不出现在下拉中
    ],
    teleopTask: "teleop", // 遥操当前生效的任务名; 开始本批次时与所选任务不同则重启遥操
    wasReady: false, // 上次推送时是否就绪: 进入就绪时检查一次磁盘空间
    review: null, // 待验收的段
    log: [],
    alertsActive: new Set(), // 已写入日志且仍在持续的告警 (见 alerts.js)
    disk: { board: 186, local: 712, perSegGb: 4.2, low: false },
    oldBatch: { name: "20261201-下午", pending: 2 },
    lastWearer: "张三",
    orphan: null,
    pending: {}, // 处理中的命令
    calib: null, // 标定引导
    wizard: null, // 结束批次向导
    batchApplying: null,
    // 应用外壳顶部状态 (对应 AppShell.tsx: 后端连接态, 只读租约, 模拟模式徽标).
    shell: { connection: "connected", readOnly: false, mockMode: false },
    demo: { startTimeout: false, startResult: "recording", nextResult: "saved", calibFail: false, orphanTakeover: true, boardStopFail: false },
  };
}

// level: info 普通操作 / ok 成功, 完成 / warn 需要留意 / error 失败, 需要处理.
export function log(state, who, text, level = "info") {
  state.log.unshift({ t: now(), who, text, level });
  state.log.length = Math.min(state.log.length, 30);
}
