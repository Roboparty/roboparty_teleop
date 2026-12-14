import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { CommandConfirmDialog } from "@src/app/CommandConfirmDialog";
import { CapturePage } from "@src/features/capture/CapturePage";
import { useAppStore } from "@src/shared/store/appStore";
import {
  makeBaseSnapshot,
  makeExitedWizard,
  makeOpenBatchSnapshot,
  makeReview,
  withBoardServices,
} from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";
import { setupAppStore } from "@tests/support/store";

/**
 * Page-level wiring only: how the page routes component events through the store, which dialog
 * owns which entry point, and where cross-component content is placed. Component behaviour lives
 * in the component's own test file.
 */
const KEYBOARD = { who: "操作员 (键盘)" };
const PAGE = { who: undefined };

const store = setupAppStore();

function renderPage(snapshot = makeBaseSnapshot()) {
  useAppStore.setState({ snapshot });
  return renderInRouter(<><CapturePage /><CommandConfirmDialog /></>);
}

const mainPane = () => within(document.getElementById("cp-main")!);

describe("CapturePage commands", () => {
  it("keeps the disk alert out of the page and routes checklist commands through the store", () => {
    renderPage();
    // DESIGN.md §6: no top disk banner above the batch bar; alerts live in the bottom activity log.
    expect(screen.queryByRole("button", { name: "去数据页回传并清理" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /机器人使能/ }));
    fireEvent.click(screen.getByRole("button", { name: "使能并回零双手" }));
    expect(store.sendCommand).toHaveBeenCalledWith("robot_control", { action: "enable" }, PAGE);
  });

  it("dispatches keyboard shortcuts and logs a warning for C on PICO", () => {
    const snapshot = makeBaseSnapshot();
    snapshot.capture.device = "pico";
    renderPage(snapshot);

    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).toHaveBeenCalledWith("follow", {}, KEYBOARD);

    fireEvent.keyDown(window, { key: "c" });
    expect(store.logLocalNote).toHaveBeenCalledWith("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准", "warn");
  });

  it("suspends capture shortcuts while a page dialog is open", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: /展开预览/ }));
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).toHaveBeenCalledExactlyOnceWith("follow", {}, KEYBOARD);
  });

  it("offers restore from the review menu and the X shortcut without inline banners", async () => {
    const user = userEvent.setup();
    const snapshot = makeOpenBatchSnapshot("review");
    snapshot.capture.review = { ...makeReview(), trial: true, marks: [], robot_following: true, robot_restoring: false };
    renderPage(snapshot);

    expect(screen.queryByText("机器人仍在跟随, 建议先复原")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "更多处理方式" }));
    const restoreItem = await screen.findByRole("menuitem", { name: /复原/ });
    expect(restoreItem).toHaveAttribute("title", snapshot.capture.restore_note);
    expect(restoreItem).toHaveTextContent("X");
    await user.click(restoreItem);
    expect(store.sendCommand).toHaveBeenCalledWith("restore", {}, PAGE);

    fireEvent.keyDown(window, { key: "x" });
    expect(store.sendCommand).toHaveBeenCalledWith("restore", {}, KEYBOARD);

    // Accepting stays possible while the robot still follows.
    const accept = screen.getByRole("button", { name: "确认, 准备下一段" });
    expect(accept).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "成功" }));
    expect(accept).toBeEnabled();
  });
});

describe("CapturePage board services", () => {
  it("opens the start dialog from checklist #2 and submits it through the store", () => {
    const snapshot = makeBaseSnapshot();
    withBoardServices(snapshot, { state: "stopped", can_start: true, start_reason: null });
    renderPage(snapshot);

    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    fireEvent.click(mainPane().getByRole("button", { name: "启动板端服务" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "启动板端服务" }));
    expect(store.sendCommand).toHaveBeenCalledWith(
      "board_services_start",
      { ego: false, password: "robo", require_password: true },
      PAGE,
    );
  });

  it("shows board service receipts in the activity log instead of checklist #2", () => {
    const snapshot = makeBaseSnapshot();
    const logPath = "/tmp/board-start_20261209.log";
    const failure = `板端启动脚本失败 (退出码 1); 缺少会话: capture_session; 日志: ${logPath}`;
    withBoardServices(snapshot, {
      state: "partial",
      can_start: false,
      can_stop: true,
      last_result: {
        action: "start", label: "启动板端服务", status: "failed", message: failure,
        updated_at: "2026-12-09T11:26:35Z", log_path: logPath,
      },
    });
    snapshot.capture.log = [{ id: 2, time: "11:26:35", who: "系统", text: `启动板端服务: ${failure}`, level: "error" }];
    renderPage(snapshot);

    fireEvent.click(screen.getByRole("button", { name: /机器人链路与录制服务/ }));
    expect(mainPane().queryByText(new RegExp(logPath))).not.toBeInTheDocument();
    expect(within(screen.getByRole("log", { name: "最近操作" })).getByText(new RegExp(logPath))).toBeInTheDocument();
  });

  it("restores focus to the wizard stop button when its confirmation closes", async () => {
    const user = userEvent.setup();
    const snapshot = makeBaseSnapshot();
    snapshot.capture.wizard = makeExitedWizard();
    store.sendCommand.mockImplementationOnce(async () => {
      useAppStore.setState({ confirmDialog: {
        cmd: "board_services_stop",
        args: {},
        prompt: { code: "BOARD_SERVICES_STOP", title: "停止板端服务", text: "确认停止？", confirm_label: "确认停止", token: "stop", rev: 10 },
      } });
      return { ok: false };
    });
    renderPage(snapshot);

    const stop = screen.getByRole("button", { name: "停止板端服务" });
    await user.click(stop);
    expect(store.sendCommand).toHaveBeenCalledWith("board_services_stop", {}, PAGE);
    const confirm = within(await screen.findByRole("alertdialog", { name: "停止板端服务" }));
    expect(confirm.getByRole("button", { name: "取消 (Esc)" })).toHaveFocus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(stop).toHaveFocus());
  });
});
