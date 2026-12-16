import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { BatchView } from "@src/shared/api/generated/ws-stream";
import { Batchbar } from "@src/features/capture/Batchbar";

function batch(patch: Partial<BatchView> = {}): BatchView {
  return {
    id: "b1", name: "20261214-下午", state: "draft", wearer: "张三", device: "PN-Link",
    task: null, task_id: null, trial: false, done: 0, redo: 0, deferred: 0, total: 0,
    task_editable: true, task_lock: "",
    task_options: [
      { id: "tk_1", name: "pick_cup", title: "抓取水杯放入托盘", source: "platform", done: 24, target: 60 },
      { id: "t_old", name: "old_code", title: "old_code", source: "local", done: 2, target: 10 },
    ],
    ...patch,
  };
}

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function renderBar(b: BatchView, onSelectTask = vi.fn()) {
  render(
    <MemoryRouter initialEntries={["/capture"]}>
      <Routes>
        <Route
          path="*"
          element={<Batchbar batch={b} reviewSegId="" onSelectTask={onSelectTask} onRename={vi.fn()} onOpenWizard={vi.fn()} onNote={vi.fn()} />}
        />
      </Routes>
      <Where />
    </MemoryRouter>,
  );
  return onSelectTask;
}

describe("Batchbar task menu", () => {
  it("lists task titles with code and progress, marks local tasks, and links to the task page", async () => {
    const user = userEvent.setup();
    const onSelect = renderBar(batch());
    await user.click(screen.getByRole("button", { name: /任务: 未选择/ }));
    const item = screen.getByRole("menuitem", { name: /抓取水杯放入托盘/ });
    expect(item).toHaveTextContent("pick_cup · 累计 24 / 60 段 · 剩余 36 段");
    expect(screen.getByRole("menuitem", { name: /old_code/ })).toHaveTextContent("本地任务");
    await user.click(item);
    expect(onSelect).toHaveBeenCalledWith("tk_1");

    await user.click(screen.getByRole("button", { name: /任务: 未选择/ }));
    await user.click(screen.getByRole("menuitem", { name: "查看我的任务" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/tasks");
  });

  it("shows the bound task as title · code and opens its requirements", async () => {
    const user = userEvent.setup();
    renderBar(batch({ state: "open", task_editable: false, task: "pick_cup", task_id: "tk_1", task_title: "抓取水杯放入托盘", task_lock: "本批次已绑定该任务, 不可更换" }));
    const v = screen.getByRole("button", { name: /任务: 抓取水杯放入托盘 · pick_cup/ });
    await user.click(v);
    expect(screen.getByTestId("where")).toHaveTextContent("/tasks/tk_1");
  });
});
