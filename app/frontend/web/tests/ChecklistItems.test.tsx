import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ChecklistItems } from "../src/features/capture/checklist/ChecklistItems";
import { makeBaseSnapshot } from "./fixtures/capture";

describe("ChecklistItems in recheck dialogs", () => {
  it("shows readiness state without allowing changes to robot or input configuration", async () => {
    const user = userEvent.setup();
    const onCommand = vi.fn();
    render(
      <MemoryRouter>
        <ChecklistItems
          checks={makeBaseSnapshot().capture.checks} openId={null} activeId={null}
          inDialog onCommand={onCommand} onOpenFloatPreview={vi.fn()}
        />
      </MemoryRouter>,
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
