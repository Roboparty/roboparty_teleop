import { now } from "./time.js";

export function initialState() {
  return {
    robotLink: true,
    robotMode: null, // 使能方式: "web" 网页下发 | "board" 板端人工
    robotEnable: "none", // 网页使能: none | enabling | enabled
    robotReady: false, // 板端人工使能: 操作员确认已使能, 推理中, 站姿正常, 周围无人
    device: null, // "pnlink" | "pico"
    deviceState: "none", // none | connecting | connected
    picoHands: false,
    aux: { dj06: "connected", xbox: "none" },
    calibrated: false, // PN-Link 标定完成 / PICO 已在头显内校准
    previewOk: false,
    publish: true,
    teleop: "standby", // standby | following | restoring | hold
    followAt: 0,
    inputFault: null, // { ch, at }
    rec: { state: "idle", startedAt: 0, frozenAt: 0, wasRecording: false, sessionId: null },
    seg: null, // 进行中的段
    resultUnknown: false,
    batch: null,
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
    demo: { startTimeout: false, nextResult: "saved", calibFail: false, orphanTakeover: true },
  };
}

// level: info 普通操作 / ok 成功, 完成 / warn 需要留意 / error 失败, 需要处理.
export function log(state, who, text, level = "info") {
  state.log.unshift({ t: now(), who, text, level });
  state.log.length = Math.min(state.log.length, 30);
}
