import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { WizardView } from "@src/shared/api/generated/ws-stream";
import type { CommandOutcome } from "@src/shared/store/appStore";
import { EndBatchWizard } from "@src/features/capture/dialogs/EndBatchWizard";
import { makeExitedWizard } from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";

function renderWizard(wizard: WizardView) {
  const onCommand = vi.fn<(cmd: string, args?: Record<string, unknown>) => Promise<CommandOutcome>>()
    .mockResolvedValue({ ok: true });
  const ui = (w: WizardView) => (
    <Routes>
      <Route path="/capture" element={<EndBatchWizard wizard={w} onCommand={onCommand} />} />
      <Route path="/data" element={<p>数据页</p>} />
    </Routes>
  );
  const view = renderInRouter(ui(wizard));
  return { onCommand, rerender: (w: WizardView) => view.rerender(ui(w)) };
}

const dialog = () => within(screen.getByRole("dialog", { name: /结束批次/ }));

describe("EndBatchWizard board step", () => {
  it("offers the web stop once teleop has exited", async () => {
    const user = userEvent.setup();
    const { onCommand } = renderWizard(makeExitedWizard());
    await user.click(dialog().getByRole("button", { name: "停止板端服务" }));
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("board_services_stop");
  });

  it("offers recheck after an unconfirmed stop and shows the recheck receipt", async () => {
    const user = userEvent.setup();
    const logPath = "/tmp/board-stop.log";
    const updatedAt = "2026-12-09T06:00:00Z";
    const { onCommand, rerender } = renderWizard(makeExitedWizard({
      last_result: {
        action: "stop", status: "unknown", label: "停止板端服务", message: "SSH 执行超时", updated_at: updatedAt, log_path: logPath,
      },
    }));

    expect(dialog().getByRole("alert")).toHaveTextContent(logPath);
    expect(dialog().getByRole("button", { name: "停止板端服务" })).toBeEnabled();
    await user.click(dialog().getByRole("button", { name: "重新检查板端会话" }));
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("board_services_check");

    rerender(makeExitedWizard({
      last_result: { action: "check", status: "succeeded", label: "检查板端会话", message: "板端会话仍在运行", updated_at: updatedAt },
    }));
    expect(dialog().getByRole("status")).toHaveTextContent("板端会话仍在运行");
    expect(dialog().queryByRole("alert")).toBeNull();
  });

  it("shows a spinner on recheck while board sessions are being checked", () => {
    renderWizard(makeExitedWizard({ state: "unknown", busy: true, busy_action: "check", can_stop: false }));
    const checkBtn = dialog().getByRole("button", { name: "重新检查板端会话" });
    expect(checkBtn).toBeDisabled();
    expect(checkBtn).toHaveClass("is-busy");
    expect(checkBtn.querySelector(".spin")).not.toBeNull();
  });
});

describe("EndBatchWizard completion", () => {
  it("disables both completion actions while stopping and navigates only after a successful close", async () => {
    const user = userEvent.setup();
    const { onCommand, rerender } = renderWizard(
      makeExitedWizard({ busy: true, busy_action: "stop", can_stop: false }, { board_closed: true }),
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
    expect(onCommand).not.toHaveBeenCalled();

    rerender(makeExitedWizard({}, { board_closed: true }));
    onCommand.mockResolvedValueOnce({ ok: false, error: "正在停止板端服务, 请等待结果" });
    await user.click(upload);
    expect(onCommand).toHaveBeenLastCalledWith("wizard_close");
    await waitFor(() => expect(upload).toBeEnabled());
    expect(screen.queryByText("数据页")).toBeNull();
    await user.click(upload);
    expect(await screen.findByText("数据页")).toBeVisible();
  });
});
