import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ReviewCard } from "@src/features/capture/ReviewCard";
import { makeReview } from "@tests/support/fixtures";

const markTags = ["抖动", "手滑"];

describe("ReviewCard", () => {
  it("preserves selected mark timestamps, trims the note, and resets the next segment", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn();
    const review = makeReview();
    const props = { review, markTags, restoreNote: "复原安全提示", onCommand };
    const { rerender } = render(<ReviewCard {...props} />);
    const submit = screen.getByRole("button", { name: "确认, 准备下一段" });
    expect(submit).toBeDisabled();
    expect(screen.getByRole("button", { name: "抖动" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("radio", { name: "成功" }));
    fireEvent.change(screen.getByLabelText("备注"), { target: { value: "  测试备注  " } });
    await user.click(submit);
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("accept", {
      completion: "成功", tags: ["抖动"], marks: review.marks, note: "测试备注",
    });

    rerender(<ReviewCard {...props} review={{ ...review, session_id: "s2", seq: 2, marks: [] }} />);
    expect(screen.getByRole("button", { name: "确认, 准备下一段" })).toBeDisabled();
    expect(screen.getByLabelText("备注")).toHaveValue("");
    expect(screen.getByRole("button", { name: "抖动" })).toHaveAttribute("aria-pressed", "false");
  });

  it("omits removed mark entries and retains newly selected tags in the submission", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn();
    render(<ReviewCard review={makeReview()} markTags={markTags} restoreNote="复原安全提示" onCommand={onCommand} />);
    await user.click(screen.getByRole("radio", { name: "成功" }));
    await user.click(screen.getByRole("button", { name: "抖动" }));
    await user.click(screen.getByRole("button", { name: "手滑" }));
    await user.click(screen.getByRole("button", { name: "确认, 准备下一段" }));
    expect(onCommand).toHaveBeenCalledExactlyOnceWith("accept", {
      completion: "成功", tags: ["手滑"], marks: [], note: "",
    });
  });
});
