import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppSnapshot } from "../src/shared/api/generated/ws-stream";
import { useAppStore } from "../src/shared/api/store";
import { CapturePage } from "../src/features/capture/CapturePage";

function makeBaseSnapshot(): AppSnapshot {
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
          hint: "网页仅展示上次服务回执 (非实时状态), 完成后请现场核对再勾选确认.",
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
        default_ego: true,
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

describe("CapturePage", () => {
  const sendCommand = vi.fn().mockResolvedValue({ ok: true });
  const logLocalNote = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    sendCommand.mockClear();
    logLocalNote.mockClear();
    useAppStore.setState({
      clientId: "cli-test",
      connection: "connected",
      snapshot: makeBaseSnapshot(),
      confirmDialog: null,
      sendCommand,
      logLocalNote,
    });
  });

  it("renders disk alert banner above batchbar and step-by-step web robot enable controls with manual ack", () => {
    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    // Formal 7034cfe disk alert banner above batch bar.
    expect(screen.getByRole("alert")).toHaveTextContent("存储空间偏低");
    expect(screen.getByRole("button", { name: "去数据页回传并清理" })).toBeInTheDocument();

    // Expand checklist item #3 ("机器人使能").
    fireEvent.click(screen.getByRole("button", { name: /机器人使能/ }));
    expect(screen.getByText(/上次服务回执 \(使能并回零双手, 非实时状态\):/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "使能并回零双手" }));
    expect(sendCommand).toHaveBeenCalledWith("robot_control", { action: "enable" }, { who: undefined });

    fireEvent.click(screen.getByLabelText("已使能, 双手已回零, 推理中, 站姿正常, 周围无人"));
    expect(sendCommand).toHaveBeenCalledWith("set_check", { field: "robotReady", value: true }, { who: undefined });
  });

  it("shows top restore prompt banner in ReviewCard when robot is still following without blocking accept", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "review";
    snap.capture.disk_alert = null;
    snap.capture.batch!.state = "open";
    snap.capture.review = {
      seq: 1,
      trial: true,
      session_id: "20261208_140000_abcd1234",
      duration_s: 15,
      duration_text: "00:15",
      result: "saved",
      counts_final: true,
      missing_topics: [],
      marks: [],
      opened: true,
      error: null,
      pending: null,
      wearer: "张三",
      trial_batch: false,
      robot_following: true,
      robot_restoring: false,
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    expect(screen.getByText("机器人仍在跟随, 建议先复原")).toBeInTheDocument();
    expect(screen.getByText(/复原只让目标回站姿, 不等于停机/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "复原" }));
    expect(sendCommand).toHaveBeenCalledWith("restore", {}, { who: undefined });

    // Confirm remains usable after picking completion even while still following.
    const acceptBtn = screen.getByRole("button", { name: "确认, 准备下一段" });
    expect(acceptBtn).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "成功" }));
    expect(acceptBtn).not.toBeDisabled();
  });

  it("dispatches keyboard shortcuts and rejects C for PICO into activity log", () => {
    const snap = makeBaseSnapshot();
    snap.capture.device = "pico";
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.keyDown(window, { key: "a" });
    expect(sendCommand).toHaveBeenCalledWith("follow", {}, { who: "操作员 (键盘)" });

    fireEvent.keyDown(window, { key: "c" });
    expect(logLocalNote).toHaveBeenCalledWith("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准", "warn");
  });

  it("exposes status refresh for an unresolved recording in a draft batch", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "capturing";
    snap.capture.disk_alert = null;
    snap.capture.result_unknown = true;
    useAppStore.setState({ snapshot: snap });

    render(<MemoryRouter><CapturePage /></MemoryRouter>);

    expect(screen.getByRole("alert")).toHaveTextContent("结果未知");
    fireEvent.click(screen.getByRole("button", { name: "刷新状态" }));
    expect(sendCommand).toHaveBeenCalledWith("refresh_status", {}, { who: undefined });
  });

  it("forwards the session confirmation token to the orphan stop command", () => {
    useAppStore.setState({
      confirmDialog: {
        cmd: "select_device",
        args: { device: "pnlink" },
        prompt: {
          code: "ORPHAN_RECORDING",
          title: "板端已有进行中的录制",
          text: "请确认处理板端录制。",
          confirm_label: "停止并保存这段录制",
          token: "session-token",
          rev: 10,
          resolve_cmd: "orphan_stop",
        },
      },
    });

    render(<MemoryRouter><CapturePage /></MemoryRouter>);

    fireEvent.click(screen.getByRole("button", { name: "停止并保存这段录制" }));
    expect(sendCommand).toHaveBeenCalledWith("orphan_stop", {}, { confirmToken: "session-token", who: undefined });
  });

  it("opens StartBoardServicesModal from checklist #2 with --ego checked by default and submits sudo password", () => {
    const snap = makeBaseSnapshot();
    const stoppedBoard = {
      ssh_ok: true,
      state: "stopped" as const,
      sessions: [
        { name: "inference_session", alive: false },
        { name: "joy_session", alive: false },
        { name: "dexhand_session", alive: false },
        { name: "capture_session", alive: false },
      ],
      busy: false,
      busy_action: null,
      checked_at: "2026-12-09T06:00:00Z",
      message: "SSH 已连通, 未发现运行中的板端 screen 会话",
      can_start: true,
      start_reason: null,
      can_stop: false,
      stop_reason: "当前未发现运行中的板端会话",
      default_ego: true,
      requires_password: true,
      robot_user: "robo",
      robot_host: "192.168.137.250",
      last_result: null,
    };
    snap.capture.board_services = stoppedBoard;
    snap.capture.checks[1] = {
      id: "link",
      no: 2,
      name: "机器人链路与录制服务",
      method: "自动",
      pass: false,
      problem: { object: "板端服务", text: "SSH 已连通, 板端服务尚未启动." },
      board_services: stoppedBoard,
      actions: [{ act: "nav", target: "/settings", label: "查看诊断" }],
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    // Expand checklist item #2 and open start dialog.
    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    fireEvent.click(screen.getByRole("button", { name: "启动板端服务" }));

    const egoCheckbox = screen.getByLabelText(/启用 EGO 双目相机/) as HTMLInputElement;
    expect(egoCheckbox.checked).toBe(true);

    const pwInput = screen.getByLabelText(/机器人 SSH 用户密码/);
    const submitBtns = screen.getAllByRole("button", { name: "启动板端服务" });
    const modalSubmit = submitBtns[submitBtns.length - 1];
    expect(modalSubmit).toBeDisabled();

    fireEvent.change(pwInput, { target: { value: "robo" } });
    expect(modalSubmit).not.toBeDisabled();

    fireEvent.click(modalSubmit);
    expect(sendCommand).toHaveBeenCalledWith(
      "board_services_start",
      { ego: true, password: "robo", require_password: true },
      { who: undefined },
    );
  });

  it("exposes web stop button in EndBatchWizard step 4 once teleop has exited", () => {
    const snap = makeBaseSnapshot();
    const runningBoard = {
      ...snap.capture.board_services!,
      can_stop: true,
      stop_reason: null,
    };
    snap.capture.board_services = runningBoard;
    snap.capture.wizard = {
      step1: { pass: true, text: "已确认: 没有进行中或待完成的录制", wrap_up: false },
      robot_supported: true,
      exited: true,
      exiting: false,
      board_closed: false,
      board_services: runningBoard,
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
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "停止板端服务" }));
    expect(sendCommand).toHaveBeenCalledWith("board_services_stop", {}, { who: undefined });
  });
});
