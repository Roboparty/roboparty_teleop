// 模拟后端: 仅用于原型演示. 无依赖, 普通脚本, 提供全局对象 MockBackend.
// 扮演 app/README.md 第 5 节中的 B4 (录制状态), B5 (就绪), B6 (采集编排): 持有全部状态和顺序 / 防错规则,
// 按 5.4 "视图模型: 前端只渲染" 给出 mode, 拍, 主按钮, 可用性与原因, 告警条. 页面 (capture.js) 只渲染视图, 不做业务判断.
// 所有数据均为假数据. 演示时长做了压缩, 见 T.

const MockBackend = (() => {
  "use strict";

  // 演示用时长 (毫秒). 与真实值不同的已在注释中写明.
  const T = {
    ack: 300, // 命令回执
    startConfirm: 1200, // starting → recording
    resultUnknown: 5000, // 实际为 45 秒
    transition: 2000 + 300, // 身体过渡 2000 ms + 余量 (双手 300 ms 在其内)
    saving: 2500,
    connect: 1000,
    picoHands: 2500,
    batchStart: 900,
    teleopRestart: 2600,
    exitTeleop: 1500,
    refresh: 800,
    calibTick: 500, // 倒计时每拍, 实际 1 秒
    calibCollect: 4000,
    calibWait: 1500,
  };

  const DEVICES = { pnlink: "PN-Link", pico: "PICO" };
  const CHANNELS = { body: "身体", left: "左手", right: "右手" };
  const WEARERS = ["张三", "李四", "王五", "赵六"];
  const MARK_TAGS = ["抖动", "输入超时", "手滑", "机器人异常", "其他"];

  // 四拍动作在各设备上的按键 (4.4.4). 按钮上只显示键盘与当前设备.
  const KEYS = {
    record_start: { keyboard: "B", dj06: "右滑", xbox: "B", pico: "右 B" },
    follow: { keyboard: "A", dj06: "实体 A", xbox: "A", pico: "右 A" },
    restore: { keyboard: "X", dj06: "实体 B 短按", xbox: "X", pico: "左 X" },
    stop_save: { keyboard: "S", dj06: "左滑", xbox: "Y", pico: "左 Y" },
  };
  const AUX_NAMES = { dj06: "DJ06", xbox: "Xbox", pico: "PICO 手柄" };

  let s;
  const timers = new Set();
  const listeners = new Set();

  function initialState() {
    return {
      robotLink: true,
      robotReady: false, // 人工: 已使能, 推理中, 站姿正常, 周围无人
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
      disk: { board: 186, local: 712, perSegGb: 4.2, low: false },
      oldBatch: { name: "20261201-下午", pending: 2, ignored: false },
      lastWearer: "张三",
      orphan: null,
      pending: {}, // 处理中的命令
      calib: null, // 标定引导
      wizard: null, // 结束批次向导
      batchApplying: null,
      demo: { startTimeout: false, nextResult: "saved", calibFail: false, orphanTakeover: true },
    };
  }

  // ---------- 工具 ----------
  const now = () => Date.now();
  const pad = (n) => String(n).padStart(2, "0");
  const clock = (t) => { const d = new Date(t); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; };
  const mmss = (sec) => { sec = Math.max(0, Math.floor(sec)); return `${pad(Math.floor(sec / 60))}:${pad(sec % 60)}`; };
  const ymd = (d = new Date()) => `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}`;
  const hex = (n) => Array.from({ length: n }, () => "0123456789abcdef"[Math.floor(Math.random() * 16)]).join("");
  const sessionId = (t = now()) => { const d = new Date(t); return `${ymd(d)}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}_${hex(8)}`; };
  const batchName = (d = new Date()) => `${ymd(d)}-${d.getHours() < 12 ? "上午" : d.getHours() < 18 ? "下午" : "晚上"}`;

  function later(ms, fn) {
    const id = setTimeout(() => { timers.delete(id); fn(); emit(); }, ms);
    timers.add(id);
  }
  // 每次状态变化后先做自动迁移 (就绪后自动建草稿批次), 再通知页面.
  function emit() { ensureBatch(); for (const fn of listeners) fn(); }
  // level: info 普通操作 / ok 成功, 完成 / warn 需要留意 / error 失败, 需要处理.
  function log(who, text, level = "info") {
    s.log.unshift({ t: now(), who, text, level });
    s.log.length = Math.min(s.log.length, 30);
  }
  function auxKey() {
    if (s.device === "pico" && s.deviceState === "connected") return "pico";
    if (s.aux.dj06 === "connected") return "dj06";
    if (s.aux.xbox === "connected") return "xbox";
    return null;
  }
  function deviceWho() { const k = auxKey(); return k ? `穿戴者 (${AUX_NAMES[k]})` : "穿戴者"; }
  function keysOf(cmd) {
    const k = KEYS[cmd];
    if (!k) return [];
    const out = [{ dev: "键盘", key: k.keyboard }];
    const a = auxKey();
    if (a) out.push({ dev: a === "pico" ? "PICO" : AUX_NAMES[a], key: k[a] });
    return out;
  }
  function elapsed() {
    const r = s.rec;
    if (r.state === "recording" || r.state === "saving") return (now() - r.startedAt) / 1000;
    if (r.state === "unknown" && r.wasRecording) return (r.frozenAt - r.startedAt) / 1000;
    return 0;
  }
  const inTransition = () => s.teleop === "following" && now() - s.followAt < T.transition;
  const recordingLike = () => s.rec.state === "recording" || (s.rec.state === "unknown" && s.rec.wasRecording);

  // ---------- 就绪: 准备清单 (4.4.2) ----------
  function checklist() {
    const dev = s.device ? DEVICES[s.device] : null;
    const devOk = s.deviceState === "connected" && (s.device !== "pico" || s.picoHands) && !s.inputFault;
    const items = [];
    const linkOk = s.robotLink && s.rec.state !== "unknown";
    items.push({
      id: "link", no: 1, name: "机器人链路与录制服务", method: "自动", pass: linkOk,
      summary: linkOk ? "已读到录制状态: 待录制" : "",
      problem: linkOk ? null : { object: "机器人", text: "未连接到机器人. 请检查网线, 然后查看诊断." },
      actions: linkOk ? [] : [{ act: "nav-closed", label: "查看诊断", target: "设置页" }],
    });
    items.push({
      id: "robot", no: 2, name: "机器人已就绪", method: "人工", pass: s.robotReady,
      summary: s.robotReady ? "已确认: 已使能, 推理中, 站姿正常, 周围无人" : "",
      check: { field: "robotReady", label: "已使能, 推理中, 站姿正常, 周围无人", checked: s.robotReady },
      hint: "请向板端操作员确认. 链路重连, 长时间暂停后自动取消勾选, 需重新确认.",
    });
    let devProblem = null;
    if (!s.device) devProblem = { text: "请选择本批次使用的输入设备." };
    else if (s.deviceState === "connecting") devProblem = { text: `正在连接 ${dev}…`, processing: true };
    else if (s.device === "pico" && !s.picoHands) devProblem = { object: "PICO", text: "左手, 右手无数据. 请在头显内完成校准并点击 Send." };
    else if (s.inputFault) devProblem = { object: `${dev} ${CHANNELS[s.inputFault.ch]}`, text: "输入已中断. 请检查设备连接." };
    items.push({
      id: "device", no: 3, name: "输入设备", method: "选择 + 自动", pass: devOk,
      summary: devOk ? `${dev} 已连接, 三路数据有效` : "",
      problem: devProblem,
      deviceSelect: { value: s.device, state: s.deviceState, ok: devOk, locked: s.rec.state !== "idle" || !!s.review, lockReason: "仅在待录制时可更换设备" },
      aux: [
        { name: "DJ06", state: s.aux.dj06 },
        { name: "Xbox", state: s.aux.xbox },
      ],
    });
    const calibItem = { id: "calib", no: 4, name: "标定", method: s.device === "pico" ? "人工" : "引导", pass: s.calibrated };
    if (!devOk && !s.calibrated) {
      calibItem.blocked = "请先连接输入设备";
    } else if (s.device === "pico") {
      calibItem.summary = s.calibrated ? "已在头显内校准" : "";
      calibItem.check = { field: "calibrated", label: "已在头显内校准", checked: s.calibrated };
    } else {
      calibItem.summary = s.calibrated ? "PN-Link 标定完成" : "";
      if (!s.calibrated) {
        calibItem.problem = { text: "尚未标定. 标定前页面会自动让目标复原." };
        calibItem.actions = [{ act: "cmd", cmd: "calib_open", label: "开始标定", primary: true, keys: [{ dev: "键盘", key: "C" }] }];
      } else {
        calibItem.actions = [{ act: "cmd", cmd: "calib_open", label: "重新标定" }];
      }
    }
    items.push(calibItem);
    const previewItem = { id: "preview", no: 5, name: "预览核对", method: "人工", pass: s.previewOk };
    if (!s.calibrated && !s.previewOk) previewItem.blocked = "请先完成标定";
    else {
      previewItem.summary = s.previewOk ? "预览正常" : "";
      previewItem.check = { field: "previewOk", label: "预览正常", checked: s.previewOk };
      previewItem.hint = "缓慢活动身体和双手, 在实时预览中确认人体与目标对应且无明显抖动. 出现扭曲请重新标定.";
      if (!s.previewOk) previewItem.actions = [{ act: "ui", ui: "float-open", label: "放大查看预览" }];
    }
    items.push(previewItem);
    // 站姿只在开录前检查; 录制进行中跟随是正常状态, 不算失效.
    const inSegment = recordingLike() || s.rec.state === "starting" || s.rec.state === "saving";
    const stance = s.teleop === "standby" || inSegment;
    const pubOk = s.publish && stance;
    const pubItem = {
      id: "publish", no: 6, name: "发布许可与站姿", method: "自动", pass: pubOk,
      summary: pubOk ? (s.teleop === "standby" ? "发布许可已开, 目标处于站姿" : "发布许可已开 (录制中不检查站姿)") : "",
    };
    if (!s.publish) {
      pubItem.problem = { object: "发布许可", text: "已关闭. 请打开发布许可." };
      pubItem.actions = [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可", primary: true }];
    } else if (!stance) {
      pubItem.problem = { object: "目标", text: s.teleop === "restoring" ? "正在复原…" : "不在站姿." };
      if (s.teleop !== "restoring") pubItem.actions = [{ act: "cmd", cmd: "restore", label: "复原", keys: keysOf("restore") }];
    }
    items.push(pubItem);
    return items;
  }
  const allPass = () => checklist().every((c) => c.pass);

  // ---------- 守卫 (5.8): 硬限制返回 hard, 软限制返回 soft ----------
  const hard = (text, code) => ({ hard: text, code });
  const soft = (code, text, confirmLabel) => ({ soft: { code, text, confirmLabel } });

  function guard(cmd) {
    const r = s.rec.state;
    if (s.pending[cmd]) return hard("处理中, 请等待结果");
    switch (cmd) {
      case "record_start": {
        if (s.review) return hard("请先确认上一段", "PENDING_ACCEPT");
        if (s.resultUnknown) return hard("开录结果未知, 只能刷新状态", "RESULT_UNKNOWN");
        if (r === "unknown") return hard("无法读取录制状态, 请检查机器人连接", "RECORD_UNKNOWN");
        if (r === "starting") return hard("正在开始录制");
        if (r === "recording") return hard("正在录制中");
        if (r === "saving") return hard("正在保存, 请等待最终结果");
        const fail = checklist().find((c) => !c.pass);
        if (fail) return hard(`尚未就绪: ${fail.name}未通过`, "NOT_READY");
        if (!s.batch || s.batch.state !== "open") return hard("请先开始本批次");
        if (s.batchApplying) return hard("正在应用任务名");
        return null;
      }
      case "follow": {
        if (s.deviceState !== "connected") return hard("尚未连接输入设备");
        if (s.inputFault) return hard(`${CHANNELS[s.inputFault.ch]}输入已超时, 无法开始跟随`, "NO_FRESH_INPUT");
        if (s.device === "pico" && !s.picoHands) return hard("左右手柄无数据, 无法开始跟随", "NO_FRESH_INPUT");
        if (s.teleop === "following") return hard("已在跟随");
        if (s.teleop === "restoring") return hard("正在复原, 请等待过渡结束");
        if (r === "saving") return hard("正在保存, 请等待最终结果");
        if (!recordingLike()) return soft("FOLLOW_BEFORE_RECORD", "尚未开始录制, 本次跟随过渡不会被录入, 仍要跟随?", "仍要跟随");
        if (!s.publish) return soft("PUBLISH_OFF", "发布许可已关闭, 目标不会发给机器人. 仍要跟随?", "仍要跟随");
        return null;
      }
      case "restore": {
        if (s.teleop === "restoring") return hard("正在复原");
        if (s.teleop === "standby") return hard("目标已在站姿");
        return null;
      }
      case "stop_save":
      case "stop_only": {
        if (r === "starting") return hard("正在开始录制, 请等待确认");
        if (r === "saving") return hard("正在保存, 请等待最终结果");
        if (!recordingLike()) return hard("当前没有进行中的录制");
        if (cmd === "stop_only") return soft("STOP_ONLY", "仅停止录制, 不复原. 机器人会继续跟随穿戴者, 且下一段起点不一致. 仍要停止录制?", "仍要停止");
        if (s.seg && s.seg.followed && !s.seg.restored && s.teleop !== "standby")
          return soft("STOP_BEFORE_RESTORE", "尚未复原, 机器人会继续跟随, 且下一段起点不一致. 仍要停止录制?", "仍要停止");
        return null;
      }
      case "wrap_up": {
        if (r === "saving") return hard("正在保存, 请等待最终结果");
        if (!recordingLike()) return hard("当前没有进行中的录制");
        return null;
      }
      case "mark":
        if (!recordingLike()) return hard("仅在录制中可标记");
        return null;
      case "recalibrate":
      case "change_wearer":
        if (r !== "idle" && r !== "error") return hard("录制期间不可执行, 请先停止并保存", "RECORDING_ACTIVE");
        if (s.review) return hard("请先确认上一段");
        if (cmd === "recalibrate" && s.device !== "pnlink") return s.device === "pico" ? null : hard("请先选择输入设备");
        return null;
      case "end_batch":
        if (!s.batch) return hard("当前没有批次");
        return null;
      default:
        return null;
    }
  }

  // ---------- 视图 ----------
  function mode() {
    if (s.review) return "review";
    if (s.rec.state === "saving") return "saving";
    if (s.rec.state === "starting" || recordingLike()) return "capturing";
    return allPass() ? "ready" : "not_ready";
  }

  function primaryAction(cmd, label, extra = {}) {
    const g = guard(cmd);
    return {
      cmd, label, keys: keysOf(cmd),
      enabled: !g || !g.hard,
      reason: g && g.hard ? g.hard : null,
      processing: !!s.pending[cmd],
      ...extra,
    };
  }

  function beatsView() {
    const r = s.rec.state;
    const seg = s.seg;
    const steps = [
      { n: 1, label: "开录", state: "pending", meta: "" },
      { n: 2, label: "跟随", state: "pending", meta: "" },
      { n: 3, label: "复原", state: "pending", meta: "" },
      { n: 4, label: "保存", state: "pending", meta: "" },
    ];
    let primary = null;
    let alt = null;
    let beat = 1;
    let note = null;

    if (r === "starting" || s.pending.record_start) {
      steps[0].state = "processing"; steps[0].meta = "开始中…";
      primary = { label: "开始中…", processing: true, enabled: false, keys: [] };
    } else if (r === "saving") {
      beat = 4;
      steps.slice(0, 3).forEach((st) => (st.state = "done"));
      steps[0].meta = seg ? `完成 · ${clock(seg.startedAt)}` : "完成";
      steps[1].meta = seg && seg.followed ? "完成" : "未跟随";
      steps[2].meta = seg && seg.restored ? "完成" : "未复原";
      steps[3].state = "processing"; steps[3].meta = "保存中…";
      primary = { label: "保存中…", processing: true, enabled: false, keys: [] };
      note = "正在等待最终保存结果, 期间锁定开始录制, 结束批次和更换设备.";
    } else if (recordingLike() && seg) {
      steps[0].state = "done"; steps[0].meta = `完成 · ${clock(seg.startedAt)}`;
      if (!seg.followed) {
        beat = 2;
        steps[1].state = "next";
        primary = primaryAction("follow", "开始跟随");
      } else {
        beat = 3;
        steps[1].state = "done"; steps[1].meta = `完成 · 录制内 ${mmss(seg.followedAtSec)}`;
        if (s.teleop === "following" && inTransition()) {
          steps[1].state = "processing"; steps[1].meta = "过渡中 · 请保持站稳";
          primary = { label: "过渡中", processing: true, enabled: false, keys: [], reason: "跟随过渡中 (身体约 2 s, 双手约 0.3 s), 请保持站稳" };
        } else if (s.teleop === "following") {
          steps[1].state = "active"; steps[1].meta = "进行中 · 执行任务";
          steps[2].state = "next";
          primary = primaryAction("restore", "复原");
          note = "执行任务中. 任务做完再点复原.";
        } else if (s.teleop === "restoring") {
          steps[2].state = "processing"; steps[2].meta = "复原中…";
          primary = { label: "复原中…", processing: true, enabled: false, keys: [], reason: "复原过渡中 (约 2 s)" };
        } else if (s.teleop === "hold") {
          steps[1].state = "active"; steps[1].meta = "已中断 · 需重新跟随";
          steps[2].state = "next";
          primary = primaryAction("follow", "重新跟随");
          alt = primaryAction("restore", "直接复原");
          note = "输入已恢复, 需要重新跟随.";
        } else if (seg.restored) {
          beat = 4;
          steps[2].state = "done"; steps[2].meta = "完成";
          steps[3].state = "next";
          primary = primaryAction("stop_save", "停止并保存");
        } else {
          steps[2].state = "next";
          primary = primaryAction("restore", "复原");
        }
      }
      if (s.rec.state === "unknown") {
        // 录制中状态未知: 保持当前拍, 变灰; 停止入口保持可用 (5.8 拍的推导).
        primary = primaryAction("stop_save", "停止并保存");
        alt = null;
        note = "录制状态未知, 板端可能仍在录制. 停止入口保持可用; 恢复连接后读取状态再决定, 不要重启采集.";
      }
    } else {
      steps[0].state = "next";
      primary = primaryAction("record_start", "开始录制");
    }
    return { beat, steps, primary, alt, note };
  }

  function batchView() {
    const b = s.batch;
    if (!b) return null;
    const segs = b.segments;
    const count = (st) => segs.filter((x) => x.status === st).length;
    return {
      name: b.name, state: b.state, task: b.task, wearer: b.wearer, target: b.target,
      device: s.device ? DEVICES[s.device] : "—",
      done: segs.filter((x) => x.status === "accepted" || x.status === "deferred").length,
      redo: count("redo"), deferred: count("deferred"), total: segs.length,
      canEditTask: s.rec.state === "idle" && !s.review && !s.batchApplying,
      applying: s.batchApplying,
    };
  }

  function precheckView() {
    const b = s.batch;
    if (!b || b.state !== "draft") return null;
    const free = Math.min(s.disk.board, s.disk.local);
    return {
      disk: { board: s.disk.board, local: s.disk.local, segs: Math.floor(free / s.disk.perSegGb), low: s.disk.low },
      old: s.oldBatch.pending > 0 && !s.oldBatch.ignored ? { name: s.oldBatch.name, pending: s.oldBatch.pending } : null,
      task: b.task, target: b.target,
      applying: s.batchApplying,
    };
  }

  function telemetryView() {
    const live = s.deviceState === "connected";
    return Object.keys(CHANNELS).map((ch) => {
      let state = "none";
      if (live) state = "live";
      if (live && s.device === "pico" && !s.picoHands && ch !== "body") state = "nodata";
      if (s.inputFault && s.inputFault.ch === ch) state = "stale";
      return { ch, name: CHANNELS[ch], state };
    });
  }
  // 遥测读数 (约 5 Hz 刷新), 单独提供, 不进入视图签名.
  function telemetryReadings() {
    const out = {};
    for (const t of telemetryView()) {
      if (t.state === "live") out[t.ch] = { hz: 49.6 + Math.random() * 0.6, age: Math.round(8 + Math.random() * 10) };
      else if (t.state === "stale") out[t.ch] = { hz: null, age: now() - s.inputFault.at + 300 };
      else out[t.ch] = { hz: null, age: null };
    }
    return out;
  }

  function teleopText() {
    if (s.inputFault && (s.teleop === "following" || s.teleop === "hold")) return { text: "输入中断, 保持", tone: "warn" };
    if (s.teleop === "following") return inTransition() ? { text: "启动中", tone: "busy" } : { text: "控制中", tone: "primary" };
    if (s.teleop === "restoring") return { text: "复原中", tone: "busy" };
    if (s.teleop === "hold") return { text: "保持, 需重新跟随", tone: "warn" };
    return { text: "待启动", tone: "neutral" };
  }

  function recordingText() {
    const r = s.rec.state;
    if (r === "unknown") return { text: "状态未知", tone: "warn", timer: s.rec.wasRecording, stale: true };
    if (s.resultUnknown) return { text: "结果未知", tone: "warn" };
    if (r === "starting") return { text: "开始中…", tone: "busy" };
    if (r === "recording") return { text: "录制中", tone: "primary", timer: true };
    if (r === "saving") return { text: "保存中…", tone: "busy", timer: true };
    if (s.review && s.review.result === "saved" && !s.review.missingTopics.length) return { text: "待录制 · 上一段已保存", tone: "success" };
    if (s.review) return { text: "保存不完整", tone: "error" };
    return { text: "待录制", tone: "neutral" };
  }

  function statusbarView() {
    const checks = checklist();
    const failed = checks.filter((c) => !c.pass).length;
    const segs = s.batch ? s.batch.segments : [];
    const savedSegs = segs.filter((x) => x.result === "saved").length;
    const todo = s.oldBatch.pending + savedSegs + segs.filter((x) => x.status === "deferred").length;
    return {
      ready: failed === 0 ? { text: "就绪", tone: "success" } : { text: `未就绪 · ${failed} 项`, tone: "warn" },
      robot: s.robotLink ? { text: "已连接", tone: "success" } : { text: "连接断开", tone: "error" },
      input: !s.device ? { name: "输入设备", text: "未连接", tone: "neutral" }
        : s.deviceState === "connecting" ? { name: DEVICES[s.device], text: "连接中", tone: "busy" }
        : s.inputFault ? { name: DEVICES[s.device], text: "输入中断", tone: "error" }
        : { name: DEVICES[s.device], text: "已连接", tone: "success" },
      aux: s.aux.dj06 !== "none"
        ? { name: "DJ06", text: s.aux.dj06 === "connected" ? "已连接" : "连接断开", tone: s.aux.dj06 === "connected" ? "success" : "error" }
        : null,
      teleop: teleopText(),
      recording: recordingText(),
      telemetry: s.deviceState !== "connected" ? { text: "数据不可用", tone: "neutral" }
        : s.inputFault ? { text: "数据过期", tone: "warn" } : { text: "实时", tone: "success" },
      publish: { on: s.publish, processing: !!s.pending.publish_toggle },
      todo,
      tasks: 0,
    };
  }

  function bannersView() {
    const out = [];
    if (s.orphan) {
      out.push(s.orphan.takeover
        ? { id: "orphan", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${s.orphan.id}, 不是本页发起的.`, next: "先确认并保存这段录制, 再继续.", actions: [{ act: "cmd", cmd: "orphan_stop", label: "停止并保存这段录制", confirm: true }] }
        : { id: "orphan", level: "error", object: "进行中的录制", problem: `发现一段进行中的录制 ${s.orphan.id}, 页面无法接管.`, next: "请在板端停止并确认保存结果, 完成后刷新状态.", actions: [{ act: "cmd", cmd: "orphan_refresh", label: "已在板端处理, 刷新状态" }] });
    }
    if (s.rec.state === "unknown" && s.rec.wasRecording) {
      out.push({ id: "recunknown", level: "warn", object: "录制状态", problem: "超过 3 秒未更新, 无法确认当前状态. 板端可能仍在录制.", next: "检查机器人网线与连接. 恢复后读取状态再决定, 不要重启采集." });
    }
    if (s.inputFault) {
      const ms = now() - s.inputFault.at + 300;
      out.push({ id: "input", level: "error", object: `${DEVICES[s.device]} ${CHANNELS[s.inputFault.ch]}`, problem: `输入已中断${recordingLike() ? ", 该路目标保持并停止跟随" : ""}.`, liveAge: true, ageMs: ms,
        next: "检查手套连接与无线. 恢复后点击「重新跟随」, 长时间不恢复则一键收尾.",
        actions: recordingLike() ? [{ act: "ui", ui: "mark-open", label: "标记异常" }] : [] });
    }
    if (!s.publish) {
      out.push({ id: "publish", level: "warn", object: "发布许可", problem: "已关闭, 目标不会发给机器人. 预览, 计时, 录制照常.", next: "需要机器人跟随时打开发布许可.", actions: [{ act: "cmd", cmd: "publish_toggle", label: "打开发布许可" }] });
    }
    if (s.aux.dj06 === "disconnected") {
      out.push({ id: "dj06", level: "warn", object: "DJ06", problem: "连接断开. 页面按钮和键盘快捷键仍可用.", next: recordingLike() ? "如有进行中的录制, 先用页面停止并保存, 再重连设备." : "重连设备后重启遥操 (设置页)." });
    }
    if (s.disk.low) {
      out.push({ id: "disk", level: "warn", object: "板端磁盘", problem: `剩余空间低 (${s.disk.board} GB, 约可再录 ${Math.floor(s.disk.board / s.disk.perSegGb)} 段). 空间不足会导致保存不完整.`, next: "先去数据页回传并清理, 再继续采集.", actions: [{ act: "nav-closed", label: "去数据页清理", target: "数据页" }] });
    }
    return out;
  }

  function reviewView() {
    const r = s.review;
    if (!r) return null;
    let error = null;
    if (r.result === "incomplete") error = { title: "保存不完整", reason: "写盘时 EGO 视频流中断, counts_final 为 false.", advice: "数据保留在板端, 默认不直接使用. 检查 EGO 连接与磁盘空间后, 建议标记需重采." };
    else if (r.missingTopics.length) error = { title: "缺失话题", reason: `已保存, 但缺少 ${r.missingTopics.join(", ")}.`, advice: "检查推理是否开始, 发布许可是否开启, 输入与 DDS. 该段通常需要重采." };
    return { ...r, error, durationText: mmss(r.duration), wearers: WEARERS, wearerDefault: s.lastWearer };
  }

  function wizardView() {
    const w = s.wizard;
    if (!w) return null;
    const r = s.rec.state;
    const s1 = r === "idle" && !s.review && !s.pending.record_start;
    let s1Text = "已确认: 没有进行中或待完成的录制, 末段结果已记录.";
    if (recordingLike() || r === "starting") s1Text = "仍在录制. 请先复原, 再停止并保存 (可用一键收尾).";
    else if (r === "saving") s1Text = "正在保存, 等待最终结果…";
    else if (s.review) s1Text = "上一段尚未验收. 请先确认或选择稍后补记.";
    const segs = s.batch ? s.batch.segments : [];
    const by = (k, v) => segs.filter((x) => x[k] === v).length;
    return {
      step1: { pass: s1, text: s1Text, wrapUp: recordingLike() },
      robotSupported: w.robotSupported,
      exited: w.exited, exiting: !!s.pending.exit_teleop,
      boardClosed: w.boardClosed,
      summary: {
        batch: s.batch ? s.batch.name : w.batchName,
        segments: segs.length,
        success: by("completion", "成功"), failed: by("completion", "失败"), interrupted: by("completion", "中断"),
        deferred: by("status", "deferred"), redo: by("status", "redo"),
        upload: segs.filter((x) => x.result === "saved").length,
      },
    };
  }

  function view() {
    const checks = checklist();
    const m = mode();
    const firstFail = checks.find((c) => !c.pass);
    return {
      mode: m,
      checks,
      passCount: checks.filter((c) => c.pass).length,
      focusPreview: m === "not_ready" && firstFail && firstFail.id === "preview",
      batch: batchView(),
      precheck: precheckView(),
      beats: beatsView(),
      seg: s.seg ? { seq: s.seg.seq, trial: s.seg.trial, sessionId: s.rec.sessionId } : null,
      recUnknown: s.rec.state === "unknown" && s.rec.wasRecording,
      resultUnknown: s.resultUnknown,
      review: reviewView(),
      banners: bannersView(),
      statusbar: statusbarView(),
      telemetry: telemetryView(),
      preview: {
        human: s.deviceState === "connected",
        robotFollow: s.teleop === "following",
        heldCh: s.inputFault ? s.inputFault.ch : null,
        publishOff: !s.publish,
        device: s.device ? DEVICES[s.device] : null,
      },
      log: s.log.map((e) => ({ time: clock(e.t), who: e.who, text: e.text, level: e.level })),
      more: {
        wrap_up: guard("wrap_up"), recalibrate: guard("recalibrate"), change_wearer: guard("change_wearer"), stop_only: guard("stop_only"),
        recalibLabel: s.device === "pico" ? "重新校准 (头显内)" : "重新标定",
      },
      markEnabled: !guard("mark"),
      markTags: MARK_TAGS,
      calib: s.calib ? { ...s.calib } : null,
      wizard: wizardView(),
      endBatch: guard("end_batch"),
      demo: { ...s.demo, robotLink: s.robotLink, inputFault: !!s.inputFault, dj06: s.aux.dj06 === "connected", diskLow: s.disk.low, device: s.device },
      wearers: WEARERS,
      lastWearer: s.lastWearer,
    };
  }

  // ---------- 内部状态迁移 ----------
  function ensureBatch() {
    if (!s.batch && allPass() && s.rec.state === "idle") {
      s.batch = { name: batchName(), task: "teleop", target: 20, state: "draft", wearer: s.lastWearer, segments: [] };
      log("系统", `已就绪, 自动创建批次 ${s.batch.name} (草稿)`);
      return true;
    }
    return false;
  }

  function beginStarting(who) {
    s.rec.state = "starting";
    const seq = s.batch.segments.length + 1;
    s.seg = { seq, trial: seq === 1, followed: false, restored: false, marks: [], startedAt: now(), origin: who };
    log(who, "开始录制");
    if (s.demo.startTimeout) {
      s.demo.startTimeout = false;
      const startedAt = now();
      later(T.resultUnknown, () => {
        if (s.rec.state !== "starting") return;
        s.resultUnknown = true;
        s.seg.startedAt = startedAt;
        log("系统", "开录请求 45 秒无结果, 结果未知", "warn");
      });
      return;
    }
    later(T.startConfirm, () => {
      if (s.rec.state !== "starting") return;
      confirmRecording();
    });
  }
  function confirmRecording() {
    s.rec.state = "recording";
    s.rec.startedAt = s.seg.startedAt;
    s.rec.sessionId = sessionId(s.seg.startedAt);
    s.rec.wasRecording = true;
    s.resultUnknown = false;
  }

  function doFollow(who) {
    const again = s.teleop === "hold";
    s.teleop = "following";
    s.followAt = now();
    if (s.seg && recordingLike()) {
      if (!s.seg.followed) s.seg.followedAtSec = elapsed();
      s.seg.followed = true;
      s.seg.restored = false;
    }
    log(who, again ? "重新跟随" : "开始跟随");
  }
  function doRestore(who, then) {
    s.teleop = "restoring";
    log(who, "复原");
    later(T.transition, () => {
      if (s.teleop !== "restoring") return;
      s.teleop = "standby";
      if (s.seg && s.seg.followed) s.seg.restored = true;
      then && then();
    });
  }
  function doStop(who) {
    s.rec.state = "saving";
    s.rec.wasRecording = false;
    log(who, "停止并保存");
    const result = s.demo.nextResult;
    s.demo.nextResult = "saved";
    later(T.saving, () => {
      const seg = s.seg;
      const dur = (now() - s.rec.startedAt) / 1000;
      s.rec.state = "idle";
      s.review = {
        seq: seg.seq, trial: seg.trial, sessionId: s.rec.sessionId,
        path: `/home/rp/recordings/${s.rec.sessionId}`,
        duration: dur,
        result: result === "incomplete" ? "incomplete" : "saved",
        countsFinal: result !== "incomplete",
        missingTopics: result === "missing" ? ["/dexhand_right/cmd"] : [],
        device: s.device ? DEVICES[s.device] : "—",
        batch: s.batch.name, task: s.batch.task,
        marks: seg.marks.map((m) => ({ tag: m.tag, at: mmss(m.at), note: m.note })),
        origin: seg.origin,
      };
      s.seg = null;
      s.rec.sessionId = null;
      log("系统", result === "incomplete" ? "录制保存不完整" : result === "missing" ? "已保存, 但有缺失话题" : "录制已保存", result === "incomplete" ? "error" : result === "missing" ? "warn" : "ok");
    });
  }

  function resetChecks(reason) {
    s.calibrated = false;
    s.previewOk = false;
    if (reason) log("系统", reason, "warn");
  }

  // ---------- 命令 ----------
  // 返回 Promise<{ok} | {confirm:{code,text,confirmLabel}} | {error}>. 与 5.14 的命令回执一致: 先回执, 状态由推送更新.
  function command(cmd, args = {}) {
    const who = args.who || "操作员 (页面)";
    const g = guard(cmd);
    if (g && g.hard) return Promise.resolve({ error: g.hard, code: g.code });
    if (g && g.soft && !args.confirmed) return Promise.resolve({ confirm: g.soft });

    const ack = (fn, ms = T.ack) => new Promise((resolve) => {
      s.pending[cmd] = true;
      emit();
      later(ms, () => { delete s.pending[cmd]; fn(); resolve({ ok: true }); });
    });

    switch (cmd) {
      case "record_start": return ack(() => beginStarting(who));
      case "follow": return ack(() => doFollow(who));
      case "restore": return ack(() => doRestore(who));
      case "stop_save":
      case "stop_only": return ack(() => doStop(who));
      case "wrap_up":
        return ack(() => {
          log(who, "一键收尾");
          if (s.seg && s.seg.followed && !s.seg.restored && s.teleop !== "standby") doRestore("系统 (一键收尾)", () => doStop("系统 (一键收尾)"));
          else doStop("系统 (一键收尾)");
        });
      case "refresh_status":
        return ack(() => {
          if (s.resultUnknown) { confirmRecording(); log("系统", "刷新状态: 已确认开始录制", "ok"); }
        }, T.refresh);
      case "publish_toggle":
        return ack(() => { s.publish = !s.publish; log(who, s.publish ? "打开发布许可" : "关闭发布许可", s.publish ? "info" : "warn"); });
      case "mark": {
        const at = elapsed();
        s.seg.marks.push({ tag: args.tag, at, note: args.note || "" });
        log(who, `标记异常: ${args.tag} (录制内 ${mmss(at)})`, "warn");
        emit();
        return Promise.resolve({ ok: true, at: mmss(at) });
      }
      case "set_check": {
        const { field, value } = args;
        s[field] = value;
        if (field === "calibrated" && !value) s.previewOk = false;
        emit();
        return Promise.resolve({ ok: true });
      }
      case "select_device": {
        if (s.rec.state !== "idle" || s.review) return Promise.resolve({ error: "仅在待录制时可更换设备" });
        if (s.device === args.device) return Promise.resolve({ ok: true });
        const had = !!s.device;
        s.device = args.device;
        s.deviceState = "connecting";
        s.picoHands = false;
        s.inputFault = null;
        resetChecks(had ? "已更换输入设备, 标定与预览核对需重新完成" : null);
        log(who, `选择输入设备 ${DEVICES[args.device]}`);
        emit();
        later(T.connect, () => {
          s.deviceState = "connected";
          if (s.device === "pico") later(T.picoHands, () => { s.picoHands = true; });
        });
        return Promise.resolve({ ok: true });
      }
      case "calib_open": {
        if (s.device === "pico") { resetChecks("请在头显内重新校准"); emit(); return Promise.resolve({ ok: true }); }
        if (s.rec.state !== "idle" && s.rec.state !== "error") return Promise.resolve({ error: "录制期间不可标定, 请先停止并保存" });
        s.calib = { stage: 1, ready: false, countdown: 10, progress: 0, failed: null };
        if (s.teleop !== "standby") { doRestore("系统 (标定前)"); }
        else log("系统", "标定前确认目标处于复原状态");
        emit();
        return Promise.resolve({ ok: true });
      }
      case "calib_ready": s.calib.ready = args.value; emit(); return Promise.resolve({ ok: true });
      case "calib_start": {
        const c = s.calib;
        c.stage = 2; c.countdown = 10; c.progress = 0; c.failed = null;
        log(who, "开始标定");
        const tick = () => {
          if (!s.calib || s.calib.stage !== 2) return;
          if (s.calib.countdown > 1) { s.calib.countdown -= 1; later(T.calibTick, tick); return; }
          s.calib.stage = 3;
          const t0 = now();
          const step = () => {
            if (!s.calib || s.calib.stage !== 3) return;
            s.calib.progress = Math.min(100, Math.round(((now() - t0) / T.calibCollect) * 100));
            if (s.calib.progress < 100) { later(200, step); return; }
            s.calib.stage = 4;
            later(T.calibWait, () => {
              if (!s.calib || s.calib.stage !== 4) return;
              s.calib.stage = 5;
              if (s.demo.calibFail) {
                s.demo.calibFail = false;
                s.calib.failed = "calibration failed: 动作不连续. 请缓慢, 连续地从 V-Pose 转到 B-Pose, 不要提前完成.";
                log("系统", "标定失败", "error");
              } else {
                s.calibrated = true;
                log("系统", "标定完成", "ok");
                later(1400, () => { if (s.calib && s.calib.stage === 5 && !s.calib.failed) s.calib = null; });
              }
            });
          };
          later(200, step);
        };
        later(T.calibTick, tick);
        emit();
        return Promise.resolve({ ok: true });
      }
      case "calib_retry": s.calib = { stage: 1, ready: false, countdown: 10, progress: 0, failed: null }; emit(); return Promise.resolve({ ok: true });
      case "calib_close": {
        if (s.calib && s.calib.stage > 1 && s.calib.stage < 5) log(who, "取消标定", "warn");
        s.calib = null; emit(); return Promise.resolve({ ok: true });
      }
      case "recalibrate": {
        resetChecks(s.device === "pico" ? "需在头显内重新校准, 并重新核对预览" : null);
        emit();
        return s.device === "pnlink" ? command("calib_open", args) : Promise.resolve({ ok: true });
      }
      case "change_wearer": {
        s.lastWearer = args.wearer;
        if (s.batch) s.batch.wearer = args.wearer;
        resetChecks(`更换穿戴者为 ${args.wearer}, 需重新${s.device === "pico" ? "在头显内校准" : "标定"}并核对预览`);
        emit();
        return Promise.resolve({ ok: true });
      }
      case "batch_rename": if (s.batch && args.name) { s.batch.name = args.name.trim().slice(0, 40); emit(); } return Promise.resolve({ ok: true });
      case "batch_set_target": if (s.batch) { s.batch.target = Math.max(0, parseInt(args.target, 10) || 0) || null; emit(); } return Promise.resolve({ ok: true });
      case "batch_start": {
        const b = s.batch;
        const task = (args.task || b.task).trim() || "teleop";
        const changed = task !== b.task;
        s.batchApplying = changed ? "正在应用任务名并重启遥操…" : "正在开始本批次…";
        emit();
        return new Promise((resolve) => later(changed ? T.teleopRestart : T.batchStart, () => {
          b.task = task; b.state = "open"; s.batchApplying = null;
          log(who, `开始本批次 ${b.name}, 任务 ${task}`);
          resolve({ ok: true });
        }));
      }
      case "task_apply": {
        const b = s.batch;
        const task = (args.task || "").trim();
        if (!task || task === b.task) return Promise.resolve({ ok: true });
        s.batchApplying = "正在应用任务名…";
        emit();
        return new Promise((resolve) => later(T.teleopRestart, () => {
          b.task = task; s.batchApplying = null;
          log(who, `任务名改为 ${task}`);
          resolve({ ok: true });
        }));
      }
      case "ignore_old": s.oldBatch.ignored = true; emit(); return Promise.resolve({ ok: true });
      case "accept":
      case "defer":
      case "redo": {
        const r = s.review;
        const status = { accept: "accepted", defer: "deferred", redo: "redo" }[cmd];
        s.batch.segments.push({ seq: r.seq, id: r.sessionId, trial: r.trial, result: r.result, missing: r.missingTopics.length, status, completion: args.completion || null, wearer: args.wearer || s.lastWearer, note: args.note || "", tags: args.tags || [] });
        if (args.wearer) { s.lastWearer = args.wearer; s.batch.wearer = args.wearer; }
        s.review = null;
        log(who, { accept: `确认第 ${r.seq} 段`, defer: `第 ${r.seq} 段稍后补记`, redo: `第 ${r.seq} 段标记需重采` }[cmd], { accept: "ok", defer: "info", redo: "warn" }[cmd]);
        emit();
        return Promise.resolve({ ok: true });
      }
      case "wizard_open": s.wizard = { robotSupported: false, exited: false, boardClosed: false, batchName: s.batch.name }; emit(); return Promise.resolve({ ok: true });
      case "wizard_set": s.wizard[args.field] = args.value; emit(); return Promise.resolve({ ok: true });
      case "exit_teleop":
        return ack(() => { s.wizard.exited = true; s.teleop = "standby"; log(who, "退出遥操"); }, T.exitTeleop);
      case "wizard_close": {
        const done = s.wizard && s.wizard.exited;
        if (done) {
          const segs = s.batch.segments;
          log(who, `结束批次 ${s.batch.name}`);
          s.oldBatch = { name: s.batch.name, pending: segs.filter((x) => x.result === "saved").length, ignored: false };
          s.batch = null;
          s.robotReady = false;
          s.device = null; s.deviceState = "none"; s.picoHands = false;
          resetChecks();
        }
        s.wizard = null;
        emit();
        return Promise.resolve({ ok: true, finished: done });
      }
      case "orphan_stop":
        return ack(() => { log(who, `接管并停止录制 ${s.orphan.id}`); s.orphan = null; log("系统", "该录制已保存, 请在数据页补记", "ok"); }, T.saving);
      case "orphan_refresh":
        return ack(() => { s.orphan = null; log("系统", "刷新状态: 板端已无进行中的录制", "ok"); }, T.refresh);
      default:
        return Promise.resolve({ error: "未知命令" });
    }
  }

  // ---------- 设备按键: 采集设备触发的动作, 与页面同一套状态 (4.4.4 规则 1) ----------
  function devicePress() {
    const v = beatsView();
    const p = v.primary;
    const who = deviceWho();
    if (!p || !p.cmd || !p.enabled) return Promise.resolve({ error: "当前没有可由设备触发的下一拍" });
    return command(p.cmd, { who, confirmed: true });
  }

  // ---------- 演示: 故障注入 ----------
  const demo = {
    set(key, value) { s.demo[key] = value; emit(); },
    robotLink(on) {
      if (on === s.robotLink) return;
      s.robotLink = on;
      if (!on) {
        s.rec.frozenAt = now();
        s.rec.state = "unknown";
        log("系统", "录制状态超过 3 秒未更新", "error");
      } else {
        if (s.rec.wasRecording) { s.rec.state = "recording"; log("系统", "连接已恢复, 板端仍在录制", "ok"); }
        else {
          s.rec.state = "idle";
          if (s.robotReady) { s.robotReady = false; log("系统", "链路重连, 已取消\"机器人已就绪\"确认", "warn"); }
        }
      }
      emit();
    },
    inputFault(on) {
      if (on) {
        if (s.deviceState !== "connected") return;
        s.inputFault = { ch: "right", at: now() };
        log("系统", `${DEVICES[s.device]} 右手输入中断`, "error");
      } else if (s.inputFault) {
        s.inputFault = null;
        if (s.teleop === "following") s.teleop = "hold";
        log("系统", "输入已恢复, 需要重新跟随", "ok");
      }
      emit();
    },
    dj06(on) { s.aux.dj06 = on ? "connected" : "disconnected"; log("系统", on ? "DJ06 已重连" : "DJ06 连接断开", on ? "ok" : "warn"); emit(); },
    diskLow(on) { s.disk.low = on; s.disk.board = on ? 12 : 186; emit(); },
    orphan() { s.orphan = { id: sessionId(now() - 95000), takeover: s.demo.orphanTakeover }; log("系统", `发现进行中的录制 ${s.orphan.id}`, "warn"); emit(); },
    devicePress,
  };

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
  function seedLog(entries) {
    const t = now();
    entries.forEach(([ago, who, text, level = "info"]) => s.log.push({ t: t - ago * 1000, who, text, level }));
  }
  function readyBase() {
    s.robotReady = true; s.device = "pnlink"; s.deviceState = "connected"; s.calibrated = true; s.previewOk = true;
  }

  const PRESETS = {
    initial: { label: "未就绪 · 初次进入", apply() {} },
    verify: { label: "未就绪 · 待核对预览", apply() { readyBase(); s.previewOk = false; s.log = []; seedLog([[12, "系统", "标定完成", "ok"], [40, "操作员 (页面)", "开始标定"], [58, "操作员 (页面)", "选择输入设备 PN-Link"]]); } },
    draft: { label: "就绪 · 批次前检查", apply() { readyBase(); ensureBatch(); s.log = []; seedLog([[20, "系统", `已就绪, 自动创建批次 ${s.batch.name} (草稿)`], [35, "系统", "标定完成", "ok"], [52, "操作员 (页面)", "开始标定"], [64, "操作员 (页面)", "选择输入设备 PN-Link"], [88, "系统", "链路重连, 已取消\"机器人已就绪\"确认", "warn"], [131, "系统", "录制状态超过 3 秒未更新", "error"]]); } },
    ready: { label: "就绪 · 可开始录制 (已采 4 段)", apply() {
      readyBase();
      s.batch = { name: batchName(), task: "pick_cup", target: 20, state: "open", wearer: "张三", segments: seedSegments(4) };
      seedLog([[40, "操作员 (页面)", "确认第 4 段", "ok"], [75, "系统", "录制已保存", "ok"], [80, "穿戴者 (DJ06)", "停止并保存"], [96, "穿戴者 (DJ06)", "复原"], [118, "操作员 (页面)", "标记异常: 抖动 (录制内 00:47)", "warn"], [150, "穿戴者 (DJ06)", "开始跟随"], [156, "穿戴者 (DJ06)", "开始录制"], [210, "操作员 (页面)", "第 3 段稍后补记"], [262, "系统", "DJ06 连接断开", "warn"], [270, "系统", "DJ06 已重连", "ok"]]);
    } },
    capturing: { label: "采集中 · 正在跟随, 执行任务", apply() {
      PRESETS.ready.apply();
      const t0 = now() - 42000;
      s.seg = { seq: 5, trial: false, followed: true, followedAtSec: 4, restored: false, marks: [], startedAt: t0, origin: "穿戴者 (DJ06)" };
      s.rec = { state: "recording", startedAt: t0, frozenAt: 0, wasRecording: true, sessionId: sessionId(t0) };
      s.teleop = "following"; s.followAt = now() - 38000;
      s.log = [];
      seedLog([[38, "穿戴者 (DJ06)", "开始跟随"], [42, "穿戴者 (DJ06)", "开始录制"], [90, "操作员 (页面)", "确认第 4 段", "ok"], [118, "系统", "录制已保存", "ok"], [123, "穿戴者 (DJ06)", "停止并保存"], [190, "系统", "PN-Link 右手输入中断", "error"], [201, "系统", "输入已恢复, 需要重新跟随", "ok"]]);
    } },
    review: { label: "待验收 · 已保存 (首段试采)", apply() {
      readyBase();
      s.batch = { name: batchName(), task: "pick_cup", target: 20, state: "open", wearer: "张三", segments: [] };
      const id = sessionId(now() - 70000);
      s.review = { seq: 1, trial: true, sessionId: id, path: `/home/rp/recordings/${id}`, duration: 63.4, result: "saved", countsFinal: true, missingTopics: [], device: "PN-Link", batch: s.batch.name, task: "pick_cup", marks: [{ tag: "抖动", at: "00:31", note: "" }], origin: "穿戴者 (DJ06)" };
      seedLog([[3, "系统", "录制已保存", "ok"], [6, "穿戴者 (DJ06)", "停止并保存"], [9, "穿戴者 (DJ06)", "复原"], [33, "操作员 (页面)", "标记异常: 抖动 (录制内 00:31)", "warn"], [64, "穿戴者 (DJ06)", "开始跟随"], [70, "穿戴者 (DJ06)", "开始录制"], [98, "操作员 (页面)", `开始本批次 ${s.batch.name}, 任务 pick_cup`], [121, "系统", "标定完成", "ok"]]);
    } },
    reviewBad: { label: "待验收 · 保存不完整", apply() {
      PRESETS.review.apply();
      s.batch.segments = seedSegments(4);
      Object.assign(s.review, { seq: 5, trial: false, result: "incomplete", countsFinal: false, marks: [] });
      Object.assign(s.log[0], { text: "录制保存不完整", level: "error" });
    } },
  };

  function reset(presetId = "initial") {
    for (const id of timers) clearTimeout(id);
    timers.clear();
    s = initialState();
    (PRESETS[presetId] || PRESETS.initial).apply();
    emit();
  }

  s = initialState();

  return {
    view,
    command,
    telemetryReadings,
    elapsed: () => elapsed(),
    subscribe: (fn) => (listeners.add(fn), () => listeners.delete(fn)),
    demo,
    presets: Object.entries(PRESETS).map(([id, p]) => ({ id, label: p.label })),
    reset,
    fmt: { mmss, clock },
    getBatchName: () => (s.batch ? s.batch.name : null),
  };
})();
