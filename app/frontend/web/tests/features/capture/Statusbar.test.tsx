import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BoardServiceView, StatusbarView } from "@src/shared/api/generated/ws-stream";
import { Statusbar } from "@src/features/capture/Statusbar";
import { makeBaseSnapshot, makeBoardServices } from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";

function renderStatusbar(sb: StatusbarView, boardServices: BoardServiceView | null = null) {
  renderInRouter(<Statusbar sb={sb} boardServices={boardServices} onRecheck={vi.fn()} onTogglePublish={vi.fn()} />);
  return screen.getByLabelText("状态");
}

describe("Statusbar", () => {
  it("lists board screen sessions by their component names", () => {
    renderStatusbar(makeBaseSnapshot().capture.statusbar, makeBoardServices());
    const sessions = screen.getByRole("group", { name: "板端服务状态" });
    for (const label of ["推理 (WBC)", "手柄", "灵巧手", "录制采集"]) {
      expect(within(sessions).getByText(label)).toBeInTheDocument();
    }
  });

  it("leaves the busy spinner to the main flow while saving", () => {
    const sb = makeBaseSnapshot().capture.statusbar;
    const statusbar = renderStatusbar({ ...sb, recording: { text: "保存中…", tone: "busy" } });
    expect(within(statusbar).getByText("保存中…")).toBeInTheDocument();
    expect(statusbar.querySelectorAll(".spin")).toHaveLength(0);
  });
});
