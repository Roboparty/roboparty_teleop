import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { CalibrationView } from "../src/shared/api/generated/ws-stream";
import { CalibrationGuide } from "../src/features/capture/CalibrationGuide";

describe("CalibrationGuide", () => {
  it.each([1, 2, 3, 4, 5])("renders stage %i and applies its Escape guard", (stage) => {
    const onCommand = vi.fn();
    const onNote = vi.fn();
    const calib: CalibrationView = { stage, ready: true, pose: "VB", progress: 50, countdown: 3, failed: null };
    render(<CalibrationGuide calib={calib} onCommand={onCommand} onNote={onNote} />);
    if (stage === 1) expect(screen.getByRole("button", { name: "开始" })).toBeEnabled();
    if (stage === 2) expect(screen.getByText("摆好 V-Pose, 保持稳定")).toBeInTheDocument();
    if (stage === 3) {
      expect(screen.getByText("缓慢, 连续地转到 B-Pose")).toBeInTheDocument();
      expect(screen.getByRole("progressbar", { name: "采集进度" })).toHaveAttribute("aria-valuenow", "50");
    }
    if (stage === 4) expect(screen.getByRole("status")).toHaveTextContent("等待设备结果");
    if (stage === 5) expect(screen.getByRole("button", { name: "返回准备清单" })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    if ([2, 3, 4].includes(stage)) {
      expect(onCommand).not.toHaveBeenCalled();
      expect(onNote).toHaveBeenCalledExactlyOnceWith("标定进行中, 如需中止请点右上角「取消标定」");
    } else {
      expect(onCommand).toHaveBeenCalledExactlyOnceWith("calib_close");
      expect(onNote).not.toHaveBeenCalled();
    }
  });

  it("requires readiness before starting calibration", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn();
    const props = { onCommand, onNote: vi.fn() };
    const { rerender } = render(<CalibrationGuide {...props} calib={{ stage: 1, ready: false }} />);
    expect(screen.getByRole("button", { name: "开始" })).toBeDisabled();
    await user.click(screen.getByRole("checkbox"));
    expect(onCommand).toHaveBeenLastCalledWith("calib_ready", { value: true });
    rerender(<CalibrationGuide {...props} calib={{ stage: 1, ready: true }} />);
    await user.click(screen.getByRole("button", { name: "开始" }));
    expect(onCommand).toHaveBeenLastCalledWith("calib_start");
  });

  it("offers retry after a failed calibration", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn();
    render(<CalibrationGuide calib={{ stage: 5, failed: "设备返回失败" }} onCommand={onCommand} onNote={vi.fn()} />);
    expect(screen.getByRole("alert")).toHaveTextContent("设备返回失败");
    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("calib_retry");
  });
});
