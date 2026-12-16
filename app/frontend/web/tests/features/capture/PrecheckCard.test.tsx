import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PrecheckCard } from "@src/features/capture/PrecheckCard";
import { makePrecheck } from "@tests/support/fixtures";

describe("PrecheckCard", () => {
  it.each(["-1", "1.5", "abc"])("rejects invalid planned segment count %s and focuses the field", async (value) => {
    const user = userEvent.setup();
    const onStartBatch = vi.fn();
    render(<PrecheckCard precheck={makePrecheck()} onStartBatch={onStartBatch} />);
    const target = screen.getByLabelText("计划段数");
    fireEvent.change(target, { target: { value } });
    await user.click(screen.getByRole("button", { name: /开始本批次/ }));
    expect(onStartBatch).not.toHaveBeenCalled();
    expect(target).toHaveFocus();
    expect(target).toHaveAttribute("aria-invalid", "true");
    expect(target).toHaveAccessibleDescription();
  });

  it.each(["", "0", "5"])("submits the planned count %j with the form defaults", async (value) => {
    const user = userEvent.setup();
    const onStartBatch = vi.fn();
    render(<PrecheckCard precheck={makePrecheck()} onStartBatch={onStartBatch} />);
    fireEvent.change(screen.getByLabelText("计划段数"), { target: { value } });
    await user.click(screen.getByRole("button", { name: /开始本批次/ }));
    expect(onStartBatch).toHaveBeenCalledExactlyOnceWith({
      target: value, wearer: "张三",
      meta: { instruction: "", scene: "", hands: "both", maxSec: "", note: "" },
    });
  });

  it("shows task-prescribed fields read-only and sends the task's values", async () => {
    const user = userEvent.setup();
    const onStartBatch = vi.fn();
    const onViewTask = vi.fn();
    const precheck = {
      ...makePrecheck(),
      task_title: "抓取水杯放入托盘",
      meta: { instruction: "抓起水杯", scene: "桌面", hands: "right" as const, max_sec: 60, note: "" },
      meta_locked: ["instruction", "scene", "hands", "max_sec"] as ("instruction" | "scene" | "hands" | "max_sec")[],
    };
    render(<PrecheckCard precheck={precheck} onStartBatch={onStartBatch} onViewTask={onViewTask} />);
    expect(screen.getAllByText("来自任务")).toHaveLength(4);
    expect(screen.queryByLabelText("任务指令")).not.toBeInTheDocument();
    expect(screen.getByText("60 秒")).toBeInTheDocument();
    expect(screen.getByText("抓取水杯放入托盘")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "查看任务要求" }));
    expect(onViewTask).toHaveBeenCalledWith("t1");
    fireEvent.change(screen.getByLabelText("备注"), { target: { value: "手写备注" } });
    await user.click(screen.getByRole("button", { name: /开始本批次/ }));
    expect(onStartBatch).toHaveBeenCalledExactlyOnceWith({
      target: "3", wearer: "张三",
      meta: { instruction: "抓起水杯", scene: "桌面", hands: "right", maxSec: "60", note: "手写备注" },
    });
  });

  it("blocks the start button when the task requires another input device", () => {
    const reason = "该任务要求使用 PICO, 当前选择的是 PN-Link. 请在准备清单更换输入设备.";
    render(<PrecheckCard precheck={{ ...makePrecheck(), device_block: reason }} onStartBatch={vi.fn()} />);
    expect(screen.getByRole("button", { name: /开始本批次/ })).toBeDisabled();
    expect(screen.getByText(reason)).toBeInTheDocument();
  });
});
