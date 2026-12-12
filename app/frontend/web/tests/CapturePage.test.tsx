import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppSnapshot } from "../src/shared/api/generated/ws-stream";
import { useAppStore } from "../src/shared/store/appStore";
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

function makeExitedWizardSnapshot() {
  const snapshot = makeBaseSnapshot();
  const board = { ...snapshot.capture.board_services!, can_stop: true, stop_reason: null };
  const wizard = {
    step1: { pass: true, text: "已确认: 没有进行中或待完成的录制", wrap_up: false },
    robot_supported: true,
    exited: true,
    exiting: false,
    board_closed: false,
    board_services: board,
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
  snapshot.capture.board_services = board;
  snapshot.capture.wizard = wizard;
  return { snapshot, wizard, board };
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

  it("omits top disk alert banner above batchbar and renders step-by-step web robot enable controls with manual ack", () => {
    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    // DESIGN.md §6: no top disk banner above batch bar; alerts live in bottom ActivityLog.
    expect(document.querySelector(".cp-disk-banner")).toBeNull();
    expect(screen.queryByRole("button", { name: "去数据页回传并清理" })).not.toBeInTheDocument();

    // Expand checklist item #3 ("机器人使能"): receipt stays in bottom ActivityLog, not inline.
    fireEvent.click(screen.getByRole("button", { name: /机器人使能/ }));
    expect(screen.queryByText(/上次服务回执/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "使能并回零双手" }));
    expect(sendCommand).toHaveBeenCalledWith("robot_control", { action: "enable" }, { who: undefined });

    fireEvent.click(screen.getByLabelText("已使能, 双手已回零, 推理中, 站姿正常, 周围无人"));
    expect(sendCommand).toHaveBeenCalledWith("set_check", { field: "robotReady", value: true }, { who: undefined });
  });

  it("places restore inside ReviewCard more menu (with X shortcut) without inline restore or trial banners", async () => {
    const user = userEvent.setup();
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

    // No in-step restore banner or trial tip box in ReviewCard.
    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelector(".rv-restore")).toBeNull();
    expect(mainPane.querySelector(".rv-trial-tip")).toBeNull();
    expect(screen.queryByText("机器人仍在跟随, 建议先复原")).not.toBeInTheDocument();

    // Mouse entry lives inside top-right "更多" menu with X shortcut and safety note.
    await user.click(screen.getByRole("button", { name: "更多处理方式" }));
    const restoreItem = await screen.findByRole("menuitem", { name: /复原/ });
    expect(restoreItem).toHaveAttribute("title", snap.capture.restore_note);
    expect(restoreItem).toHaveTextContent("X");
    await user.click(restoreItem);
    expect(sendCommand).toHaveBeenCalledWith("restore", {}, { who: undefined });

    // Keyboard shortcut X also remains active during review.
    fireEvent.keyDown(window, { key: "x" });
    expect(sendCommand).toHaveBeenCalledWith("restore", {}, { who: "操作员 (键盘)" });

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

  it("exposes status refresh and result-unknown tag without inline unknown-card in a draft batch", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "capturing";
    snap.capture.disk_alert = null;
    snap.capture.result_unknown = true;
    useAppStore.setState({ snapshot: snap });

    render(<MemoryRouter><CapturePage /></MemoryRouter>);

    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelector(".unknown-card")).toBeNull();
    expect(within(mainPane).getByText("结果未知")).toBeInTheDocument();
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

  it("shows board service session statuses in top statusbar and opens StartBoardServicesModal with robot IP, default password robo, and ego unchecked", () => {
    const snap = makeBaseSnapshot();
    const stoppedBoard = {
      ssh_ok: true,
      state: "stopped" as const,
      sessions: [
        { name: "inference_session", alive: false },
        { name: "joy_session", alive: true },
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
      default_ego: false,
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
      actions: [],
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    // Session statuses live in top statusbar (#capture > section.cp-statusbar).
    const statusbar = screen.getByLabelText("状态");
    expect(within(statusbar).getByText("推理 (WBC)")).toBeInTheDocument();
    expect(within(statusbar).getByText("手柄")).toBeInTheDocument();
    expect(within(statusbar).getByText("灵巧手")).toBeInTheDocument();
    expect(within(statusbar).getByText("录制采集")).toBeInTheDocument();

    // Expand checklist item #2: no diagnostics link, no inline session pills, open start dialog.
    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    expect(screen.queryByRole("button", { name: "查看诊断" })).not.toBeInTheDocument();
    const mainPane = document.getElementById("cp-main")!;
    expect(within(mainPane).queryByText("推理 (WBC)")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "启动板端服务" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByText(/start_rp1_teleop\.sh/)).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/密码仅用于本次启动/)).not.toBeInTheDocument();
    expect(within(dialog).getByText(/已物理支撑且周围无人/)).toBeVisible();

    const ipInput = within(dialog).getByLabelText(/机器人 IP/) as HTMLInputElement;
    expect(ipInput.value).toBe("192.168.137.250");
    expect(ipInput).toHaveAttribute("readonly");

    const pwInput = within(dialog).getByLabelText("密码") as HTMLInputElement;
    expect(pwInput.value).toBe("robo");

    const egoCheckbox = within(dialog).getByLabelText("启用 EGO 双目相机") as HTMLInputElement;
    expect(egoCheckbox.checked).toBe(false);
    expect(within(dialog).queryByText(/先拔下 USB/)).not.toBeInTheDocument();
    fireEvent.click(egoCheckbox);
    expect(within(dialog).getByText(/先拔下 USB.*上电启动完成后再插回/)).toBeVisible();
    fireEvent.click(egoCheckbox);

    const modalSubmit = within(dialog).getByRole("button", { name: "启动板端服务" });
    expect(modalSubmit).not.toBeDisabled();

    fireEvent.change(pwInput, { target: { value: "" } });
    expect(modalSubmit).toBeDisabled();

    fireEvent.change(pwInput, { target: { value: "robo" } });
    expect(modalSubmit).not.toBeDisabled();

    fireEvent.click(modalSubmit);
    expect(sendCommand).toHaveBeenCalledWith(
      "board_services_start",
      { ego: false, password: "robo", require_password: true },
      { who: undefined },
    );
  });

  it("exposes web stop button in EndBatchWizard step 4 once teleop has exited", () => {
    const { snapshot } = makeExitedWizardSnapshot();
    useAppStore.setState({ snapshot });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "停止板端服务" }));
    expect(sendCommand).toHaveBeenCalledWith("board_services_stop", {}, { who: undefined });
  });

  it("offers recheck after an unconfirmed board stop and shows the recheck receipt inside the wizard", async () => {
    const user = userEvent.setup();
    const { snapshot, board, wizard } = makeExitedWizardSnapshot();
    const logPath = "/tmp/board-stop.log";
    const failedStop = {
      action: "stop" as const,
      status: "unknown" as const,
      label: "停止板端服务",
      message: "SSH 执行超时",
      updated_at: "2026-12-09T06:00:00Z",
      log_path: logPath,
    };
    snapshot.capture.wizard = { ...wizard, board_services: { ...board, last_result: failedStop } };
    useAppStore.setState({ snapshot });
    render(<MemoryRouter><CapturePage /></MemoryRouter>);

    const dialog = within(screen.getByRole("dialog", { name: /结束批次/ }));
    expect(dialog.getByRole("alert")).toHaveTextContent(logPath);
    expect(dialog.getByRole("button", { name: "停止板端服务" })).toBeEnabled();
    await user.click(dialog.getByRole("button", { name: "重新检查板端会话" }));
    expect(sendCommand).toHaveBeenCalledWith("board_services_check", {}, { who: undefined });

    act(() => useAppStore.setState({
      snapshot: {
        ...snapshot,
        capture: {
          ...snapshot.capture,
          wizard: { ...wizard, board_services: { ...board, last_result: {
            action: "check", status: "succeeded", label: "检查板端会话", message: "板端会话仍在运行", updated_at: failedStop.updated_at,
          } } },
        },
      },
    }));
    expect(dialog.getByRole("status")).toHaveTextContent("板端会话仍在运行");
    expect(dialog.queryByRole("alert")).toBeNull();
  });

  it("restores focus to the stop button when its confirmation closes", async () => {
    const user = userEvent.setup();
    const { snapshot } = makeExitedWizardSnapshot();
    useAppStore.setState({ snapshot });
    sendCommand.mockImplementationOnce(async () => {
      useAppStore.setState({ confirmDialog: {
        cmd: "board_services_stop",
        args: {},
        prompt: { code: "BOARD_SERVICES_STOP", title: "停止板端服务", text: "确认停止？", confirm_label: "确认停止", token: "stop", rev: 10 },
      } });
      return { ok: false };
    });
    render(<MemoryRouter><CapturePage /></MemoryRouter>);

    const stop = screen.getByRole("button", { name: "停止板端服务" });
    await user.click(stop);
    const confirm = within(await screen.findByRole("alertdialog", { name: "停止板端服务" }));
    expect(confirm.getByRole("button", { name: "取消 (Esc)" })).toHaveFocus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(stop).toHaveFocus());
  });

  it("disables both wizard completion actions while stopping and navigates only after a successful close", async () => {
    const user = userEvent.setup();
    const { snapshot, board, wizard } = makeExitedWizardSnapshot();
    const ready = { ...wizard, board_closed: true };
    snapshot.capture.wizard = { ...ready, board_services: { ...board, busy: true, busy_action: "stop", can_stop: false } };
    useAppStore.setState({ snapshot });
    render(
      <MemoryRouter initialEntries={["/capture"]}>
        <Routes>
          <Route path="/capture" element={<CapturePage />} />
          <Route path="/data" element={<p>数据页</p>} />
        </Routes>
      </MemoryRouter>,
    );

    const upload = screen.getByRole("button", { name: "去回传本批次" });
    const stay = screen.getByRole("button", { name: "完成, 留在采集页" });
    expect(upload.closest(".modal__foot")).toBe(stay.parentElement);
    expect(upload).toHaveClass("btn--primary");
    expect(stay).toHaveClass("btn--secondary");
    expect(upload).toBeDisabled();
    expect(stay).toBeDisabled();
    await user.click(upload);
    await user.click(stay);
    expect(sendCommand).not.toHaveBeenCalled();

    act(() => useAppStore.setState({ snapshot: { ...snapshot, capture: { ...snapshot.capture, wizard: ready } } }));
    sendCommand.mockResolvedValueOnce({ ok: false, error: "正在停止板端服务, 请等待结果" });
    await user.click(upload);
    await waitFor(() => expect(upload).toBeEnabled());
    expect(screen.queryByText("数据页")).toBeNull();
    await user.click(upload);
    expect(await screen.findByText("数据页")).toBeVisible();
  });

  it("does not render board service receipts inline inside checklist #2 (receipts live in activity log)", () => {
    const snap = makeBaseSnapshot();
    const logPath = "/tmp/board-start_20261209.log";
    const partialBoard = {
      ...snap.capture.board_services!,
      state: "partial" as const,
      sessions: [
        { name: "inference_session", alive: true },
        { name: "joy_session", alive: true },
        { name: "dexhand_session", alive: true },
        { name: "capture_session", alive: false },
      ],
      can_start: false,
      can_stop: true,
      last_result: {
        action: "start" as const,
        label: "启动板端服务",
        status: "failed" as const,
        message: `板端启动脚本失败 (退出码 1); 缺少会话: capture_session; 日志: ${logPath}`,
        updated_at: "2026-12-09T11:26:35Z",
        log_path: logPath,
      },
    };
    snap.capture.board_services = partialBoard;
    snap.capture.checks = snap.capture.checks.map((c) =>
      c.id === "link" ? { ...c, pass: false, board_services: partialBoard } : c,
    );
    snap.capture.log = [
      {
        id: 2,
        time: "11:26:35",
        who: "系统",
        text: `启动板端服务: 板端启动脚本失败 (退出码 1); 缺少会话: capture_session; 日志: ${logPath}`,
        level: "error",
      },
    ];
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelector(".robot-ctrl__receipt")).toBeNull();
    expect(within(mainPane).queryByText(new RegExp(logPath))).not.toBeInTheDocument();

    const logList = screen.getByRole("log", { name: "最近操作" });
    expect(within(logList).getByText(new RegExp(logPath))).toBeInTheDocument();
  });

  it("keeps spinner only on the start board services button without duplicate processing banner above", () => {
    const snap = makeBaseSnapshot();
    const startingBoard = {
      ...snap.capture.board_services!,
      state: "stopped" as const,
      busy: true,
      busy_action: "start" as const,
      can_start: false,
      can_stop: false,
    };
    snap.capture.board_services = startingBoard;
    snap.capture.checks = snap.capture.checks.map((c) =>
      c.id === "link"
        ? {
            ...c,
            pass: false,
            problem: { object: "板端服务", text: "正在启动板端服务 (可能需要数分钟)…", processing: true },
            board_services: startingBoard,
          }
        : c,
    );
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelector(".cl-problem.is-busy")).toBeNull();
    const startBtn = within(mainPane).getByRole("button", { name: "正在启动板端服务…" });
    expect(startBtn).toBeDisabled();
    expect(startBtn.querySelector(".spin")).not.toBeNull();
  });

  it("renders PICO PC Service status, host IP, and manual retry/check buttons inside checklist #4", () => {
    const snap = makeBaseSnapshot();
    snap.capture.device = "pico";
    snap.capture.checks.push({
      id: "device",
      no: 4,
      name: "输入设备",
      method: "选择 + 自动",
      pass: false,
      device_select: {
        value: "pico",
        state: "failed",
        ok: false,
        locked: false,
        lock_reason: "",
      },
      pico_service: {
        installed: true,
        state: "failed",
        managed_by_app: false,
        busy: false,
        busy_action: null,
        pc_server_ips: ["10.43.21.46", "192.168.31.100", "172.20.1.40"],
        checked_at: "2026-12-09T14:20:00Z",
        message: "PC Service 启动后退出 (退出码 1)",
        log_path: "/tmp/pico-service.log",
        can_start: true,
        start_reason: null,
      },
      aux: [],
    });
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /输入设备/ }));
    const panel = screen.getByLabelText("PICO PC Service 状态");
    expect(within(panel).getByText(/XRoboToolkit PC Service · 启动失败/)).toBeInTheDocument();
    const recommendation = within(panel).getByText("推荐 PC Server IP").parentElement!;
    expect(within(recommendation).getByText("10.43.21.46")).toBeVisible();
    const alternatives = within(panel).getByText("备用 IP").parentElement!;
    expect(within(alternatives).getByText("192.168.31.100")).toBeVisible();
    expect(within(alternatives).getByText("172.20.1.40")).toBeVisible();
    expect(panel.querySelector(".robot-ctrl__receipt")).toBeNull();

    const retryBtn = within(panel).getByRole("button", { name: "重试启动 PC Service" });
    expect(retryBtn).toHaveAttribute("title", "PC Service 启动后退出 (退出码 1)");
    fireEvent.click(retryBtn);
    expect(sendCommand).toHaveBeenCalledWith("pico_service_start", {}, { who: undefined });

    fireEvent.click(within(panel).getByRole("button", { name: "重新检查" }));
    expect(sendCommand).toHaveBeenCalledWith("pico_service_check", {}, { who: undefined });
  });

  it("hides start button when PICO PC Service is running and displays running pill", () => {
    const snap = makeBaseSnapshot();
    snap.capture.device = "pico";
    snap.capture.checks.push({
      id: "device",
      no: 4,
      name: "输入设备",
      method: "选择 + 自动",
      pass: false,
      device_select: {
        value: "pico",
        state: "connected",
        ok: false,
        locked: false,
        lock_reason: "",
      },
      pico_service: {
        installed: true,
        state: "running",
        managed_by_app: true,
        busy: false,
        busy_action: null,
        pc_server_ips: [],
        checked_at: "2026-12-09T14:20:00Z",
        message: "PC Service 已启动 (PID 12345)",
        log_path: null,
        can_start: false,
        start_reason: "PC Service 已在运行",
      },
      aux: [],
    });
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /输入设备/ }));
    const panel = screen.getByLabelText("PICO PC Service 状态");
    expect(within(panel).getByText(/XRoboToolkit PC Service · 运行中 · 应用已拉起/)).toBeInTheDocument();
    expect(within(panel).getByText(/未检测到可推荐的地址/)).toBeVisible();
    expect(within(panel).queryByText("推荐 PC Server IP")).not.toBeInTheDocument();
    expect(within(panel).queryByText("备用 IP")).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /启动 PC Service/ })).not.toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "重新检查" })).toBeInTheDocument();
  });

  it("loads the standby 3D Viser iframe before any input device connects without showing the demo diagram", () => {
    const snap = makeBaseSnapshot();
    snap.mock_mode = false;
    snap.capture.preview = {
      available: true,
      url: "/preview/?src=standby_1234",
      state: "running",
      error: "",
      human: false,
      robot_follow: false,
      held_ch: null,
      publish_off: false,
      device: null,
      mock_mode: false,
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    const iframe = screen.getByTitle("Viser 只读实时预览");
    expect(iframe).toBeInTheDocument();
    expect(iframe).toHaveAttribute("src", "/preview/?src=standby_1234");
    expect(screen.getByText("尚未连接输入设备, 暂无人体数据")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "人体骨架与机器人目标示意" })).not.toBeInTheDocument();
  });

  it("shows a loading placeholder while 3D preview is starting and device-specific empty text before human data arrives", () => {
    const loadingSnap = makeBaseSnapshot();
    loadingSnap.mock_mode = false;
    loadingSnap.capture.preview = {
      available: false,
      url: null,
      state: "starting",
      error: "",
      human: false,
      robot_follow: false,
      held_ch: null,
      publish_off: false,
      device: null,
      mock_mode: false,
    };
    useAppStore.setState({ snapshot: loadingSnap });

    const { rerender } = render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    expect(screen.getByText("正在加载 3D 预览…")).toBeInTheDocument();
    expect(screen.queryByTitle("Viser 只读实时预览")).not.toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "人体骨架与机器人目标示意" })).not.toBeInTheDocument();

    const failedSnap = makeBaseSnapshot();
    failedSnap.mock_mode = false;
    failedSnap.capture.preview = {
      available: false,
      url: null,
      state: "failed",
      error: "无法打开待机预览日志",
      human: false,
      robot_follow: false,
      held_ch: null,
      publish_off: false,
      device: null,
      mock_mode: false,
    };
    useAppStore.setState({ snapshot: failedSnap });
    rerender(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );
    expect(screen.getByText("3D 预览启动失败")).toBeInTheDocument();
    expect(screen.getByText("无法打开待机预览日志")).toBeInTheDocument();

    const connectedNoHumanSnap = makeBaseSnapshot();
    connectedNoHumanSnap.mock_mode = false;
    connectedNoHumanSnap.capture.preview = {
      available: true,
      url: "/preview/?src=run_abcd",
      human: false,
      robot_follow: false,
      held_ch: null,
      publish_off: true,
      device: "PICO",
      mock_mode: false,
    };
    useAppStore.setState({ snapshot: connectedNoHumanSnap });
    rerender(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    expect(screen.getByTitle("Viser 只读实时预览")).toHaveAttribute("src", "/preview/?src=run_abcd");
    expect(screen.getByText("PICO 已连接, 暂无人体数据")).toBeInTheDocument();
    expect(screen.getByText(/发布许可已关闭/)).toBeInTheDocument();
  });

  it("keeps spinner only on the busy robot control button without a duplicate spinner in the web-enable option", () => {
    const snap = makeBaseSnapshot();
    const robotCheck = snap.capture.checks.find((c) => c.id === "robot")!;
    robotCheck.enable_select = {
      ...robotCheck.enable_select!,
      busy: true,
      busy_action: "enable",
      locked: true,
      controls: (robotCheck.enable_select!.controls || []).map((btn) =>
        btn.action === "enable"
          ? { ...btn, enabled: false, busy: true, reason: "正在执行" }
          : btn.group === "normal"
            ? { ...btn, enabled: false, busy: false, reason: "上一个板端操作尚未完成" }
            : btn,
      ),
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /机器人使能/ }));
    const webOption = screen.getByRole("radio", { name: /网页使能/ });
    expect(within(webOption).getByText("正在下发服务…")).toBeInTheDocument();
    expect(webOption.querySelector(".spin")).toBeNull();
    expect(webOption.querySelector(".dev__dot")).not.toBeNull();

    const enableBtn = screen.getByRole("button", { name: "使能并回零双手" });
    expect(enableBtn).toBeDisabled();
    expect(enableBtn.querySelector(".spin")).not.toBeNull();

    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelectorAll(".spin")).toHaveLength(1);
  });

  it("keeps spinner only on the busy PICO start button without a duplicate spinner in the PC Service status pill", () => {
    const snap = makeBaseSnapshot();
    snap.capture.device = "pico";
    snap.capture.checks.push({
      id: "device",
      no: 4,
      name: "输入设备",
      method: "选择 + 自动",
      pass: false,
      device_select: {
        value: "pico",
        state: "none",
        ok: false,
        locked: false,
        lock_reason: "",
      },
      pico_service: {
        installed: true,
        state: "starting",
        managed_by_app: false,
        busy: true,
        busy_action: "start",
        pc_server_ips: ["10.43.21.46"],
        checked_at: "2026-12-09T14:20:00Z",
        message: "正在启动 PC Service",
        log_path: null,
        can_start: false,
        start_reason: "PC Service 操作正在进行, 请等待完成",
      },
      aux: [],
    });
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /输入设备/ }));
    const picoOption = screen.getByRole("radio", { name: /PICO/ });
    expect(within(picoOption).getByText("正在启动 PC Service…")).toBeInTheDocument();
    expect(within(picoOption).queryByText("启动失败或已断开")).toBeNull();
    expect(picoOption.querySelector(".spin")).toBeNull();
    expect(picoOption.querySelector(".dev__dot")).not.toBeNull();

    const panel = screen.getByLabelText("PICO PC Service 状态");
    const statusPill = within(panel).getByText(/XRoboToolkit PC Service · 正在启动…/).closest(".board-svc__pill")!;
    expect(statusPill.querySelector(".spin")).toBeNull();
    expect(statusPill.querySelector(".dev__dot")).not.toBeNull();

    const startBtn = within(panel).getByRole("button", { name: "正在启动 PC Service…" });
    expect(startBtn).toBeDisabled();
    expect(startBtn.querySelector(".spin")).not.toBeNull();
    expect(panel.querySelectorAll(".spin")).toHaveLength(1);
    expect(document.getElementById("cp-main")!.querySelectorAll(".spin")).toHaveLength(1);
  });

  it("suppresses DeviceSelector spinner when PICO is connecting while PC Service button is busy", () => {
    const snap = makeBaseSnapshot();
    snap.capture.device = "pico";
    snap.capture.checks.push({
      id: "device",
      no: 4,
      name: "输入设备",
      method: "选择 + 自动",
      pass: false,
      device_select: {
        value: "pico",
        state: "connecting",
        ok: false,
        locked: false,
        lock_reason: "",
      },
      pico_service: {
        installed: true,
        state: "running",
        managed_by_app: true,
        busy: true,
        busy_action: "check",
        pc_server_ips: ["10.43.21.46"],
        checked_at: "2026-12-09T14:20:00Z",
        message: "正在检查 PC Service",
        log_path: null,
        can_start: false,
        start_reason: "PC Service 操作正在进行, 请等待完成",
      },
      aux: [],
    });
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /输入设备/ }));
    const picoOption = screen.getByRole("radio", { name: /PICO/ });
    expect(within(picoOption).getByText("正在连接…")).toBeInTheDocument();
    expect(picoOption.querySelector(".spin")).toBeNull();
    expect(picoOption.querySelector(".dev__dot")).not.toBeNull();

    const panel = screen.getByLabelText("PICO PC Service 状态");
    const checkBtn = within(panel).getByRole("button", { name: "重新检查" });
    expect(checkBtn).toBeDisabled();
    expect(checkBtn.querySelector(".spin")).not.toBeNull();
    expect(document.getElementById("cp-main")!.querySelectorAll(".spin")).toHaveLength(1);
  });

  it("keeps the stopping board-services button visible with a single spinner even when session state is unknown", () => {
    const snap = makeBaseSnapshot();
    const linkCheck = snap.capture.checks.find((c) => c.id === "link")!;
    linkCheck.pass = false;
    linkCheck.problem = { object: "板端服务", text: "正在停止板端服务…", processing: true };
    linkCheck.board_services = {
      ...snap.capture.board_services!,
      state: "unknown",
      busy: true,
      busy_action: "stop",
      can_start: false,
      can_stop: false,
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    const stopBtn = screen.getByRole("button", { name: "正在停止…" });
    expect(stopBtn).toBeDisabled();
    expect(stopBtn).toHaveClass("is-busy");
    expect(stopBtn.querySelector(".spin")).not.toBeNull();
    expect(document.getElementById("cp-main")!.querySelectorAll(".spin")).toHaveLength(1);
  });

  it("avoids duplicate spinners in BeatsCard when restoring during result_unknown", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "capturing";
    snap.capture.disk_alert = null;
    snap.capture.batch!.state = "open";
    snap.capture.result_unknown = true;
    snap.capture.beats = {
      step: 4,
      steps: [
        { n: 1, label: "跟随", state: "done", meta: "完成" },
        { n: 2, label: "开录", state: "done", meta: "完成" },
        { n: 3, label: "保存", state: "pending", meta: "" },
        { n: 4, label: "复原", state: "processing", meta: "复原中…" },
      ],
      primary: { cmd: "refresh_status", label: "刷新状态", enabled: true, processing: false },
      alt: { cmd: "restore", label: "复原中…", enabled: false, processing: true },
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    const mainPane = document.getElementById("cp-main")!;
    const restoreBtn = within(mainPane).getByRole("button", { name: "复原中…" });
    expect(restoreBtn).toBeDisabled();
    expect(restoreBtn).toHaveClass("is-busy");
    expect(restoreBtn.querySelector(".spin")).not.toBeNull();
    expect(mainPane.querySelector(".beat--processing .beat__dot .spin")).toBeNull();
    expect(mainPane.querySelectorAll(".spin")).toHaveLength(1);
  });

  it("keeps a single spinner in BeatsCard and avoids duplicate spinners in statusbar and saving tag", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "saving";
    snap.capture.disk_alert = null;
    snap.capture.batch!.state = "open";
    snap.capture.statusbar.recording = { text: "保存中…", tone: "busy" };
    snap.capture.beats = {
      step: 3,
      steps: [
        { n: 1, label: "跟随", state: "done", meta: "完成" },
        { n: 2, label: "开录", state: "done", meta: "完成" },
        { n: 3, label: "保存", state: "processing", meta: "保存中…" },
        { n: 4, label: "复原", state: "done", meta: "完成" },
      ],
      primary: { cmd: null, label: "保存中…", enabled: false, processing: true },
      alt: null,
    };
    useAppStore.setState({ snapshot: snap });

    const { rerender } = render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    const statusbar = screen.getByLabelText("状态");
    expect(statusbar.querySelectorAll(".spin")).toHaveLength(0);

    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelectorAll(".spin")).toHaveLength(1);
    const savingBtn = within(mainPane).getByRole("button", { name: "保存中…" });
    expect(savingBtn.querySelector(".spin")).not.toBeNull();

    // When footer offers an actionable restore button while saving runs in background,
    // the single spinner lives on step 3 ("保存") rather than disappearing or duplicating.
    const bgSnap = makeBaseSnapshot();
    bgSnap.capture.mode = "saving";
    bgSnap.capture.disk_alert = null;
    bgSnap.capture.batch!.state = "open";
    bgSnap.capture.statusbar.recording = { text: "保存中…", tone: "busy" };
    bgSnap.capture.beats = {
      step: 4,
      steps: [
        { n: 1, label: "跟随", state: "done", meta: "完成" },
        { n: 2, label: "开录", state: "done", meta: "完成" },
        { n: 3, label: "保存", state: "processing", meta: "保存中…" },
        { n: 4, label: "复原", state: "next", meta: "" },
      ],
      primary: { cmd: "restore", label: "复原", enabled: true, processing: false, tone: "warn" },
      alt: null,
    };
    useAppStore.setState({ snapshot: bgSnap });
    rerender(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    expect(mainPane.querySelectorAll(".spin")).toHaveLength(1);
    expect(mainPane.querySelector(".beat--processing .beat__dot .spin")).not.toBeNull();
  });

  it("shows spinner on EndBatchWizard step 4 recheck button while checking board sessions", () => {
    const snap = makeBaseSnapshot();
    const checkingBoard = {
      ...snap.capture.board_services!,
      state: "unknown" as const,
      busy: true,
      busy_action: "check" as const,
      can_stop: false,
    };
    snap.capture.board_services = checkingBoard;
    snap.capture.wizard = {
      step1: { pass: true, text: "已确认: 没有进行中或待完成的录制", wrap_up: false },
      robot_supported: true,
      exited: true,
      exiting: false,
      board_closed: false,
      board_services: checkingBoard,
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

    const checkBtn = screen.getByRole("button", { name: "重新检查板端会话" });
    expect(checkBtn).toBeDisabled();
    expect(checkBtn).toHaveClass("is-busy");
    expect(checkBtn.querySelector(".spin")).not.toBeNull();
  });

  it("moves BeatsCard restore safety note to button title and omits panel-note and sec-alert blocks", () => {
    const snap = makeBaseSnapshot();
    snap.capture.mode = "capturing";
    snap.capture.disk_alert = null;
    snap.capture.batch!.state = "open";
    snap.capture.rec_unknown = true;
    snap.capture.beats = {
      step: 4,
      steps: [
        { n: 1, label: "跟随", state: "done", meta: "完成" },
        { n: 2, label: "开录", state: "done", meta: "完成" },
        { n: 3, label: "保存", state: "done", meta: "已保存" },
        { n: 4, label: "复原", state: "next", meta: "", tone: "warn" },
      ],
      primary: { cmd: "restore", label: "复原", enabled: true, processing: false, tone: "warn", keys: [{ dev: "键盘", key: "X" }] },
      alt: { cmd: "open_review", label: "进入验收", enabled: true, processing: false },
      note: "不应渲染的步骤区提示块",
      note_warn: true,
      primary_first: true,
    };
    useAppStore.setState({ snapshot: snap });

    render(
      <MemoryRouter>
        <CapturePage />
      </MemoryRouter>,
    );

    const mainPane = document.getElementById("cp-main")!;
    expect(mainPane.querySelector(".panel-note")).toBeNull();
    expect(mainPane.querySelector(".sec-alert")).toBeNull();
    const restoreBtn = within(mainPane).getByRole("button", { name: /复原/ });
    expect(restoreBtn).toHaveAttribute("title", expect.stringContaining(snap.capture.restore_note));
  });
});
