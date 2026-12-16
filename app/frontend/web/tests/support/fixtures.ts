import type {
  AppSnapshot,
  BeatStepView,
  BoardServiceView,
  CaptureStateView,
  ChecklistItemView,
  DeviceSelectView,
  PicoServiceView,
  PrecheckView,
  PreviewView,
  ReviewView,
  SessionView,
  WizardView,
} from "@src/shared/api/generated/ws-stream";

const HOUR_MS = 3_600_000;

/** An active `admin` session logged in an hour ago, expiring in eleven hours. */
export function makeSession(patch: Partial<SessionView> = {}): SessionView {
  const now = Date.now();
  return {
    session_id: "ses_000000000001",
    account: "admin",
    display_name: "管理员",
    created_at: new Date(now - HOUR_MS).toISOString(),
    expires_at: new Date(now + 11 * HOUR_MS).toISOString(),
    mode: "active",
    account_free: false,
    release_reason: null,
    grace_s: 300,
    occupied_by: null,
    others: [],
    ...patch,
  };
}

/** The read-only view of the same account while another place (192.168.1.23) operates it. */
export function makeWatchSession(patch: Partial<SessionView> = {}): SessionView {
  const now = Date.now();
  return makeSession({
    mode: "watch",
    occupied_by: {
      session_id: "ses_00000000000a",
      ip: "192.168.1.23",
      agent: "Chrome · Windows",
      created_at: new Date(now - 2 * HOUR_MS).toISOString(),
      online: true,
      last_seen_at: new Date(now).toISOString(),
    },
    ...patch,
  });
}

export function makeBaseSnapshot(): AppSnapshot {
  return {
    rev: 10,
    server_time_ms: Date.now(),
    mock_mode: true,
    operator: { holder_id: "cli-test", connected_clients: 1 },
    capture: {
      mode: "not_ready",
      pass_count: 1,
      focus_preview: false,
      device: null,
      robot_mode: "web",
      checks: [
        {
          id: "task",
          no: 1,
          name: "任务",
          method: "选择",
          pass: false,
          problem: { text: "请在上方任务栏为本批次选择任务." },
          actions: [{ act: "cmd", cmd: "trial_select", label: "体验一段 (不绑定任务)" }],
        },
        {
          id: "link",
          no: 2,
          name: "机器人链路与录制服务",
          method: "自动",
          pass: true,
          summary: "已读到录制状态: 待录制",
        },
        {
          id: "robot",
          no: 3,
          name: "机器人使能",
          method: "选择 + 确认",
          pass: false,
          hint: "服务回执记录在下方最近操作 (非实时状态), 不等于急停; 完成后请现场目视核对再勾选确认.",
          check: {
            field: "robotReady",
            label: "已使能, 双手已回零, 推理中, 站姿正常, 周围无人",
            checked: false,
            disabled: false,
          },
          enable_select: {
            value: "web",
            ok: false,
            busy: false,
            locked: false,
            controls: [
              { action: "enable", label: "使能并回零双手", group: "normal", enabled: true, busy: false },
              { action: "reset", label: "复位关节", group: "normal", enabled: true, busy: false },
              { action: "start_inference", label: "开始推理", group: "normal", enabled: true, busy: false },
              { action: "stop_inference", label: "停止推理", group: "stop", enabled: true, busy: false },
              { action: "disable", label: "电机失能", group: "stop", enabled: true, busy: false },
            ],
            last_result: {
              action: "enable",
              label: "使能并回零双手",
              status: "succeeded",
              message: "使能服务已受理",
              updated_at: "2026-12-08T08:00:00Z",
              steps: [],
            },
          },
        },
      ],
      batch: {
        id: "b1",
        name: "20261208-下午",
        state: "draft",
        wearer: "张三",
        task: null,
        task_id: null,
        trial: false,
        plan: null,
        device: "—",
        done: 0,
        redo: 0,
        deferred: 0,
        total: 0,
        task_done: null,
        task_target: null,
        task_options: [{ id: "t1", name: "pick_cup", done: 2, target: 10 }],
        task_editable: true,
        task_lock: "",
      },
      precheck: null,
      batch_applying: null,
      disk_alert: {
        board_gb: 1.0,
        local_gb: 40.0,
        segs: 1,
        text: "存储空间偏低: 板端剩余 1.0 GB, 本机剩余 40.0 GB (约可再录 1 段).",
      },
      beats: {
        step: 1,
        steps: [
          { n: 1, label: "跟随", state: "next", meta: "" },
          { n: 2, label: "开录", state: "pending", meta: "" },
          { n: 3, label: "保存", state: "pending", meta: "" },
          { n: 4, label: "复原", state: "pending", meta: "" },
        ],
        primary: { cmd: "follow", label: "开始跟随", enabled: true, keys: [{ dev: "键盘", key: "A" }] },
        alt: null,
      },
      seg: null,
      marked_tags: [],
      rec_unknown: false,
      result_unknown: false,
      review: null,
      statusbar: {
        ready: { text: "未就绪 · 2 项", tone: "warn" },
        robot: { text: "已连接", tone: "success" },
        input: { name: "输入设备", text: "未连接", tone: "neutral" },
        aux: null,
        teleop: { text: "待启动", tone: "neutral" },
        recording: { text: "待录制", tone: "neutral" },
        telemetry: { text: "数据不可用", tone: "neutral" },
        publish: { on: false, processing: false },
        todo: 2,
      },
      telemetry: [
        { ch: "body", name: "身体", state: "na", hz: null, age_ms: null },
        { ch: "left", name: "左手", state: "na", hz: null, age_ms: null },
        { ch: "right", name: "右手", state: "na", hz: null, age_ms: null },
      ],
      preview: {
        available: false,
        url: null,
        human: false,
        robot_follow: false,
        held_ch: null,
        publish_off: true,
        device: null,
        mock_mode: true,
      },
      log: [{ id: 1, time: "14:00:00", who: "系统", text: "就绪检查已加载", level: "info" }],
      more: {
        wrap_up: { enabled: false, reason: "当前没有进行中的录制" },
        recalibrate: { enabled: false, reason: "请先选择输入设备" },
        change_wearer: { enabled: true, reason: null },
        stop_board_services: { enabled: false, reason: "请先退出本机遥操, 再停止板端服务" },
        recalib_label: "重新标定",
      },
      board_services: {
        ssh_ok: true,
        state: "running",
        sessions: [
          { name: "inference_session", alive: true },
          { name: "joy_session", alive: true },
          { name: "dexhand_session", alive: true },
          { name: "capture_session", alive: true },
        ],
        busy: false,
        busy_action: null,
        checked_at: "2026-12-09T06:00:00Z",
        message: "SSH 已连通",
        can_start: false,
        start_reason: "已连接到板端录制服务, 无需重复启动",
        can_stop: false,
        stop_reason: "请先退出本机遥操, 再停止板端服务",
        default_ego: false,
        requires_password: true,
        robot_user: "robo",
        robot_host: "192.168.137.250",
        last_result: null,
      },
      restore_note: "复原只让目标回站姿, 不等于停机. 紧急情况请用板端手柄.",
      mark_enabled: false,
      mark_tags: ["抖动", "手滑"],
      calib: null,
      wizard: null,
      wearers: ["张三", "李四"],
      last_wearer: "张三",
      shortcuts_enabled: true,
    },
  };
}

/** Base snapshot with an open batch in the given capture mode. */
export function makeOpenBatchSnapshot(mode: CaptureStateView["mode"] = "capturing"): AppSnapshot {
  const snapshot = makeBaseSnapshot();
  snapshot.capture.mode = mode;
  snapshot.capture.batch = { ...snapshot.capture.batch!, state: "open" };
  return snapshot;
}

/** The base board services (all sessions running) with overrides. */
export function makeBoardServices(patch: Partial<BoardServiceView> = {}): BoardServiceView {
  return { ...makeBaseSnapshot().capture.board_services!, ...patch };
}

/** Checklist item #2 carrying board services; it is failing unless the patch says otherwise. */
export function makeLinkCheck(board: BoardServiceView, patch: Partial<ChecklistItemView> = {}): ChecklistItemView {
  const link = makeBaseSnapshot().capture.checks.find((check) => check.id === "link")!;
  return { ...link, pass: false, board_services: board, ...patch };
}

/** Put the same board services on the statusbar source and checklist item #2, as the backend does. */
export function withBoardServices(
  snapshot: AppSnapshot,
  patch: Partial<BoardServiceView>,
  linkPatch: Partial<ChecklistItemView> = {},
): BoardServiceView {
  const board = makeBoardServices(patch);
  snapshot.capture.board_services = board;
  snapshot.capture.checks = snapshot.capture.checks.map((check) =>
    check.id === "link" ? makeLinkCheck(board, linkPatch) : check,
  );
  return board;
}

/** Checklist item #4 with PICO selected and its PC Service in the given state. */
export function makePicoDeviceCheck(
  service: Partial<PicoServiceView>,
  select: Partial<DeviceSelectView> = {},
): ChecklistItemView {
  return {
    id: "device",
    no: 4,
    name: "输入设备",
    method: "选择 + 自动",
    pass: false,
    device_select: { value: "pico", state: "none", ok: false, locked: false, lock_reason: "", ...select },
    pico_service: {
      installed: true,
      state: "running",
      managed_by_app: false,
      busy: false,
      busy_action: null,
      pc_server_ips: [],
      checked_at: "2026-12-09T14:20:00Z",
      message: "",
      log_path: null,
      can_start: false,
      start_reason: null,
      ...service,
    },
    aux: [],
  };
}

export function makePreview(patch: Partial<PreviewView> = {}): PreviewView {
  return {
    available: false,
    url: null,
    human: false,
    robot_follow: false,
    held_ch: null,
    publish_off: false,
    device: null,
    mock_mode: false,
    ...patch,
  };
}

const BEAT_LABELS = ["跟随", "开录", "保存", "复原"];

/** The four recording beats in the given states, with the meta text the backend sends for each. */
export function beatSteps(...states: BeatStepView["state"][]): BeatStepView[] {
  return states.map((state, i) => ({
    n: i + 1,
    label: BEAT_LABELS[i],
    state,
    meta: state === "done" ? "完成" : state === "processing" ? `${BEAT_LABELS[i]}中…` : "",
  }));
}

/** End-batch wizard after teleop has exited, with board services still running and stoppable. */
export function makeExitedWizard(
  boardPatch: Partial<BoardServiceView> = {},
  patch: Partial<WizardView> = {},
): WizardView {
  return {
    step1: { pass: true, text: "已确认: 没有进行中或待完成的录制", wrap_up: false },
    robot_supported: true,
    exited: true,
    exiting: false,
    board_closed: false,
    board_services: makeBoardServices({ can_stop: true, stop_reason: null, ...boardPatch }),
    summary: {
      batch: "20261209-上午",
      task: "pick_cup",
      trial: false,
      segments: 1,
      success: 1,
      failed: 0,
      interrupted: 0,
      deferred: 0,
      redo: 0,
      upload: 1,
    },
    ...patch,
  };
}

export function makePrecheck(): PrecheckView {
  return {
    disk: { local_gb: 40, per_seg_gb: 1 },
    task_id: "t1",
    task: "pick_cup",
    task_done: 2,
    task_target: 10,
    target: 3,
    wearer: "张三",
    wearers: ["张三", "李四"],
    calib_word: "标定",
  };
}

export function makeReview(): ReviewView {
  return {
    session_id: "s1",
    seq: 1,
    trial: false,
    trial_batch: false,
    wearer: "张三",
    duration_s: 2,
    duration_text: "00:02",
    result: "saved",
    counts_final: true,
    marks: [{ tag: "抖动", at: "00:01", elapsed_s: 1 }],
    error: null,
  };
}
