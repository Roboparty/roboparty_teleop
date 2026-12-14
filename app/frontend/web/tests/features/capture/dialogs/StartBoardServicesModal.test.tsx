import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StartBoardServicesModal } from "@src/features/capture/dialogs/StartBoardServicesModal";
import { makeBoardServices } from "@tests/support/fixtures";

function renderModal() {
  const props = { onClose: vi.fn(), onSubmit: vi.fn() };
  render(<StartBoardServicesModal open boardServices={makeBoardServices({ state: "stopped", can_start: true })} {...props} />);
  return { ...props, dialog: within(screen.getByRole("dialog")) };
}

describe("StartBoardServicesModal", () => {
  it("prefills the read-only robot IP and default password, and warns about EGO only when enabled", () => {
    const { dialog } = renderModal();
    expect(dialog.queryByText(/start_rp1_teleop\.sh/)).not.toBeInTheDocument();
    expect(dialog.queryByText(/密码仅用于本次启动/)).not.toBeInTheDocument();
    expect(dialog.getByText(/已物理支撑且周围无人/)).toBeVisible();

    const ipInput = dialog.getByLabelText(/机器人 IP/);
    expect(ipInput).toHaveValue("192.168.137.250");
    expect(ipInput).toHaveAttribute("readonly");
    expect(dialog.getByLabelText("密码")).toHaveValue("robo");

    const ego = dialog.getByLabelText("启用 EGO 双目相机");
    expect(ego).not.toBeChecked();
    expect(dialog.queryByText(/先拔下 USB/)).not.toBeInTheDocument();
    fireEvent.click(ego);
    expect(dialog.getByText(/先拔下 USB.*上电启动完成后再插回/)).toBeVisible();
  });

  it("requires a password and submits the start payload", () => {
    const { dialog, onClose, onSubmit } = renderModal();
    const password = dialog.getByLabelText("密码");
    const submit = dialog.getByRole("button", { name: "启动板端服务" });

    fireEvent.change(password, { target: { value: "" } });
    expect(submit).toBeDisabled();
    fireEvent.change(password, { target: { value: "robo" } });
    expect(submit).toBeEnabled();

    fireEvent.click(submit);
    expect(onSubmit).toHaveBeenCalledExactlyOnceWith({ ego: false, password: "robo", require_password: true });
    expect(onClose).toHaveBeenCalledOnce();
  });
});
