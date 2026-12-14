import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ChecklistItemView } from "@src/shared/api/generated/ws-stream";
import type { RunCommand } from "@src/features/capture/captureView";
import { ChecklistItems } from "@src/features/capture/checklist/ChecklistItems";
import { makeBaseSnapshot, makeBoardServices, makeLinkCheck, makePicoDeviceCheck } from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";

/** Render a single checklist item expanded, as the accordion shows the active item. */
function renderItem(item: ChecklistItemView) {
  const props = { onCommand: vi.fn<RunCommand>(), onOpenFloatPreview: vi.fn(), onOpenStartBoard: vi.fn() };
  renderInRouter(<ChecklistItems checks={[item]} openId={item.id} activeId={item.id} {...props} />);
  return props;
}

const spinners = () => document.querySelectorAll(".spin");

function makeRobotCheck(): ChecklistItemView {
  return makeBaseSnapshot().capture.checks.find((check) => check.id === "robot")!;
}

describe("robot enable item", () => {
  it("sends step-by-step web enable controls and the manual acknowledgement", () => {
    const { onCommand } = renderItem(makeRobotCheck());
    // The service receipt lives in the activity log, not inline.
    expect(screen.queryByText(/上次服务回执/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "使能并回零双手" }));
    expect(onCommand).toHaveBeenLastCalledWith("robot_control", { action: "enable" });

    fireEvent.click(screen.getByLabelText("已使能, 双手已回零, 推理中, 站姿正常, 周围无人"));
    expect(onCommand).toHaveBeenLastCalledWith("set_check", { field: "robotReady", value: true });
  });

  it("keeps the spinner only on the busy control, not in the web-enable option", () => {
    const robot = makeRobotCheck();
    robot.enable_select = {
      ...robot.enable_select!,
      busy: true,
      busy_action: "enable",
      locked: true,
      controls: robot.enable_select!.controls!.map((btn) =>
        btn.action === "enable"
          ? { ...btn, enabled: false, busy: true, reason: "正在执行" }
          : btn.group === "normal"
            ? { ...btn, enabled: false, busy: false, reason: "上一个板端操作尚未完成" }
            : btn,
      ),
    };
    renderItem(robot);

    const webOption = screen.getByRole("radio", { name: /网页使能/ });
    expect(within(webOption).getByText("正在下发服务…")).toBeInTheDocument();
    expect(webOption.querySelector(".spin")).toBeNull();
    expect(webOption.querySelector(".dev__dot")).not.toBeNull();

    const enableBtn = screen.getByRole("button", { name: "使能并回零双手" });
    expect(enableBtn).toBeDisabled();
    expect(enableBtn.querySelector(".spin")).not.toBeNull();
    expect(spinners()).toHaveLength(1);
  });
});

describe("board services item", () => {
  it("opens the start dialog without inline diagnostics or session pills", () => {
    const board = makeBoardServices({
      state: "stopped",
      sessions: [
        { name: "inference_session", alive: false },
        { name: "joy_session", alive: true },
        { name: "dexhand_session", alive: false },
        { name: "capture_session", alive: false },
      ],
      can_start: true,
      start_reason: null,
    });
    const { onOpenStartBoard } = renderItem(
      makeLinkCheck(board, { problem: { object: "板端服务", text: "SSH 已连通, 板端服务尚未启动." }, actions: [] }),
    );

    expect(screen.queryByRole("button", { name: "查看诊断" })).not.toBeInTheDocument();
    // Session statuses belong to the top statusbar.
    expect(screen.queryByText("推理 (WBC)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "启动板端服务" }));
    expect(onOpenStartBoard).toHaveBeenCalledOnce();
  });

  it("keeps the spinner only on the start button while starting", () => {
    const board = makeBoardServices({ state: "stopped", busy: true, busy_action: "start", can_start: false, can_stop: false });
    renderItem(makeLinkCheck(board, {
      problem: { object: "板端服务", text: "正在启动板端服务 (可能需要数分钟)…", processing: true },
    }));

    const startBtn = screen.getByRole("button", { name: "正在启动板端服务…" });
    expect(startBtn).toBeDisabled();
    expect(startBtn.querySelector(".spin")).not.toBeNull();
    expect(spinners()).toHaveLength(1);
  });

  it("keeps the stopping button visible with a single spinner when session state is unknown", () => {
    const board = makeBoardServices({ state: "unknown", busy: true, busy_action: "stop", can_start: false, can_stop: false });
    renderItem(makeLinkCheck(board, { problem: { object: "板端服务", text: "正在停止板端服务…", processing: true } }));

    const stopBtn = screen.getByRole("button", { name: "正在停止…" });
    expect(stopBtn).toBeDisabled();
    expect(stopBtn).toHaveClass("is-busy");
    expect(stopBtn.querySelector(".spin")).not.toBeNull();
    expect(spinners()).toHaveLength(1);
  });
});

describe("PICO input item", () => {
  const panel = () => screen.getByLabelText("PICO PC Service 状态");

  it("shows a failed PC Service with host IPs and manual retry/check commands", () => {
    const { onCommand } = renderItem(makePicoDeviceCheck(
      {
        state: "failed",
        pc_server_ips: ["10.43.21.46", "192.168.31.100", "172.20.1.40"],
        message: "PC Service 启动后退出 (退出码 1)",
        log_path: "/tmp/pico-service.log",
        can_start: true,
      },
      { state: "failed" },
    ));

    expect(within(panel()).getByText(/XRoboToolkit PC Service · 启动失败/)).toBeInTheDocument();
    const recommendation = within(panel()).getByText("推荐 PC Server IP").parentElement!;
    expect(within(recommendation).getByText("10.43.21.46")).toBeVisible();
    const alternatives = within(panel()).getByText("备用 IP").parentElement!;
    expect(within(alternatives).getByText("192.168.31.100")).toBeVisible();
    expect(within(alternatives).getByText("172.20.1.40")).toBeVisible();

    const retryBtn = within(panel()).getByRole("button", { name: "重试启动 PC Service" });
    expect(retryBtn).toHaveAttribute("title", "PC Service 启动后退出 (退出码 1)");
    fireEvent.click(retryBtn);
    expect(onCommand).toHaveBeenLastCalledWith("pico_service_start");
    fireEvent.click(within(panel()).getByRole("button", { name: "重新检查" }));
    expect(onCommand).toHaveBeenLastCalledWith("pico_service_check");
  });

  it("hides the start button once the PC Service runs", () => {
    renderItem(makePicoDeviceCheck(
      { managed_by_app: true, message: "PC Service 已启动 (PID 12345)", start_reason: "PC Service 已在运行" },
      { state: "connected" },
    ));

    expect(within(panel()).getByText(/XRoboToolkit PC Service · 运行中 · 应用已拉起/)).toBeInTheDocument();
    expect(within(panel()).getByText(/未检测到可推荐的地址/)).toBeVisible();
    expect(within(panel()).queryByText("推荐 PC Server IP")).not.toBeInTheDocument();
    expect(within(panel()).queryByText("备用 IP")).not.toBeInTheDocument();
    expect(within(panel()).queryByRole("button", { name: /启动 PC Service/ })).not.toBeInTheDocument();
    expect(within(panel()).getByRole("button", { name: "重新检查" })).toBeInTheDocument();
  });

  it("keeps the spinner only on the start button while the PC Service starts", () => {
    renderItem(makePicoDeviceCheck({
      state: "starting",
      busy: true,
      busy_action: "start",
      pc_server_ips: ["10.43.21.46"],
      message: "正在启动 PC Service",
      start_reason: "PC Service 操作正在进行, 请等待完成",
    }));

    const picoOption = screen.getByRole("radio", { name: /PICO/ });
    expect(within(picoOption).getByText("正在启动 PC Service…")).toBeInTheDocument();
    expect(within(picoOption).queryByText("启动失败或已断开")).toBeNull();
    expect(picoOption.querySelector(".spin")).toBeNull();
    expect(picoOption.querySelector(".dev__dot")).not.toBeNull();

    const statusPill = within(panel()).getByText(/XRoboToolkit PC Service · 正在启动…/).closest(".board-svc__pill")!;
    expect(statusPill.querySelector(".spin")).toBeNull();
    expect(statusPill.querySelector(".dev__dot")).not.toBeNull();

    const startBtn = within(panel()).getByRole("button", { name: "正在启动 PC Service…" });
    expect(startBtn).toBeDisabled();
    expect(startBtn.querySelector(".spin")).not.toBeNull();
    expect(spinners()).toHaveLength(1);
  });

  it("suppresses the device spinner while PICO connects and the PC Service check is busy", () => {
    renderItem(makePicoDeviceCheck(
      {
        managed_by_app: true,
        busy: true,
        busy_action: "check",
        pc_server_ips: ["10.43.21.46"],
        message: "正在检查 PC Service",
        start_reason: "PC Service 操作正在进行, 请等待完成",
      },
      { state: "connecting" },
    ));

    const picoOption = screen.getByRole("radio", { name: /PICO/ });
    expect(within(picoOption).getByText("正在连接…")).toBeInTheDocument();
    expect(picoOption.querySelector(".spin")).toBeNull();
    expect(picoOption.querySelector(".dev__dot")).not.toBeNull();

    const checkBtn = within(panel()).getByRole("button", { name: "重新检查" });
    expect(checkBtn).toBeDisabled();
    expect(checkBtn.querySelector(".spin")).not.toBeNull();
    expect(spinners()).toHaveLength(1);
  });
});

describe("ChecklistItems in recheck dialogs", () => {
  it("shows readiness state without allowing changes to robot or input configuration", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn<RunCommand>();
    renderInRouter(
      <ChecklistItems
        checks={makeBaseSnapshot().capture.checks} openId={null} activeId={null}
        inDialog onCommand={onCommand} onOpenFloatPreview={vi.fn()}
      />,
    );
    const readiness = screen.getByRole("checkbox");
    expect(readiness).toBeDisabled();
    for (const radio of screen.getAllByRole("radio")) expect(radio).toBeDisabled();
    expect(screen.queryByRole("button", { name: "使能并回零双手" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "体验一段 (不绑定任务)" })).not.toBeInTheDocument();
    await user.click(readiness);
    expect(onCommand).not.toHaveBeenCalled();
  });
});
