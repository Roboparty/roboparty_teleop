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
});
