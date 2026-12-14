import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { BeatsView, CaptureStateView } from "@src/shared/api/generated/ws-stream";
import type { RunCommand } from "@src/features/capture/captureView";
import { BeatsCard } from "@src/features/capture/BeatsCard";
import { CapturePage } from "@src/features/capture/CapturePage";
import { useAppStore } from "@src/shared/store/appStore";
import { beatSteps, makeOpenBatchSnapshot } from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";
import { patchCapture, setupAppStore } from "@tests/support/store";

function makeRecordingSnapshot() {
  const snapshot = makeOpenBatchSnapshot("capturing");
  snapshot.capture.seg = {
    session_id: "s1", seq: 1, trial: false,
    elapsed_s: 2, elapsed_at_ms: Date.now(), running: true,
  };
  snapshot.capture.mark_enabled = true;
  return snapshot;
}

function renderBeats(capture: CaptureStateView, beats?: Partial<BeatsView>) {
  const onCommand = vi.fn<RunCommand>();
  const ui = (patch?: Partial<BeatsView>) => (
    <BeatsCard capture={{ ...capture, beats: { ...capture.beats, ...patch } }} onCommand={onCommand} onOpenChangeWearer={vi.fn()} />
  );
  const view = render(ui(beats));
  return { onCommand, card: view.container, update: (patch: Partial<BeatsView>) => view.rerender(ui(patch)) };
}

const spinnersIn = (el: Element) => el.querySelectorAll(".spin");

describe("recording anomaly menu", () => {
  const store = setupAppStore();
  beforeEach(() => useAppStore.setState({ snapshot: makeRecordingSnapshot() }));

  it("stays open for multiple selections and reflects the backend's selected tags", async () => {
    const user = userEvent.setup();
    renderInRouter(<CapturePage />);
    const opener = screen.getByRole("button", { name: "标记异常" });
    await user.click(opener);
    await user.click(screen.getByRole("menuitemcheckbox", { name: "抖动" }));
    expect(store.sendCommand).toHaveBeenLastCalledWith("mark", { tag: "抖动", off: false }, { who: undefined });
    expect(screen.getByRole("menu", { name: "标记异常" })).toBeVisible();

    patchCapture({ marked_tags: ["抖动"] });
    expect(screen.getByRole("menuitemcheckbox", { name: "抖动" })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("menuitemcheckbox", { name: "手滑" }));
    expect(store.sendCommand).toHaveBeenLastCalledWith("mark", { tag: "手滑", off: false }, { who: undefined });
    await user.click(screen.getByRole("menuitemcheckbox", { name: "抖动" }));
    expect(store.sendCommand).toHaveBeenLastCalledWith("mark", { tag: "抖动", off: true }, { who: undefined });

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("blocks recording shortcuts while the menu has focus and restores them on dismissal", async () => {
    const user = userEvent.setup();
    renderInRouter(<CapturePage />);
    await user.click(screen.getByRole("button", { name: "标记异常" }));
    await user.keyboard("s");
    expect(store.sendCommand).not.toHaveBeenCalled();

    await user.keyboard("{Escape}s");
    expect(store.sendCommand).toHaveBeenCalledExactlyOnceWith("stop_save", {}, { who: "操作员 (键盘)" });
  });

  it("closes the menu when saving starts", async () => {
    const user = userEvent.setup();
    renderInRouter(<CapturePage />);
    await user.click(screen.getByRole("button", { name: "标记异常" }));
    patchCapture({ mode: "saving" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "标记异常" })).not.toBeInTheDocument();
  });
});

describe("BeatsCard actions", () => {
  it.each([true, false])("respects primary_first=%s", (primaryFirst) => {
    renderBeats(makeRecordingSnapshot().capture, {
      primary_first: primaryFirst,
      primary: { cmd: "stop_save", label: "保存本段", enabled: true },
      alt: { cmd: "restore", label: "复原目标", enabled: true },
    });
    const actions = screen.getAllByRole("button", { name: /^(保存本段|复原目标)$/ }).map((button) => button.textContent);
    expect(actions).toEqual(primaryFirst ? ["保存本段", "复原目标"] : ["复原目标", "保存本段"]);
  });

  it("tags an unknown result and offers recovery and refresh instead of the pending action", async () => {
    const user = userEvent.setup();
    const { onCommand } = renderBeats({ ...makeRecordingSnapshot().capture, result_unknown: true }, {
      primary: { cmd: "stop_save", label: "保存本段", enabled: true },
      alt: { cmd: "restore", label: "复原目标", enabled: true },
    });
    expect(screen.getByText("结果未知")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "保存本段" })).not.toBeInTheDocument();
    const actions = screen.getAllByRole("button", { name: /^(复原目标|刷新状态)$/ });
    expect(actions.map((button) => button.textContent)).toEqual(["复原目标", "刷新状态"]);
    await user.click(actions[0]);
    expect(onCommand).toHaveBeenLastCalledWith("restore");
    await user.click(actions[1]);
    expect(onCommand).toHaveBeenLastCalledWith("refresh_status");
  });

  it("puts the restore safety note on the button title instead of a note block", () => {
    const capture = { ...makeOpenBatchSnapshot().capture, rec_unknown: true };
    const note = "不应渲染的步骤区提示块";
    renderBeats(capture, {
      step: 4,
      steps: beatSteps("done", "done", "done", "next"),
      primary: { cmd: "restore", label: "复原", enabled: true, processing: false, tone: "warn", keys: [{ dev: "键盘", key: "X" }] },
      alt: { cmd: "open_review", label: "进入验收", enabled: true, processing: false },
      note,
      note_warn: true,
      primary_first: true,
    });
    expect(screen.queryByText(note)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /复原/ })).toHaveAttribute("title", expect.stringContaining(capture.restore_note));
  });
});

describe("BeatsCard spinners", () => {
  it("keeps the only spinner on the restore button while restoring during an unknown result", () => {
    const { card } = renderBeats({ ...makeOpenBatchSnapshot().capture, result_unknown: true }, {
      step: 4,
      steps: beatSteps("done", "done", "pending", "processing"),
      primary: { cmd: "refresh_status", label: "刷新状态", enabled: true, processing: false },
      alt: { cmd: "restore", label: "复原中…", enabled: false, processing: true },
    });
    const restoreBtn = screen.getByRole("button", { name: "复原中…" });
    expect(restoreBtn).toBeDisabled();
    expect(restoreBtn).toHaveClass("is-busy");
    expect(restoreBtn.querySelector(".spin")).not.toBeNull();
    expect(card.querySelector(".beat--processing .beat__dot .spin")).toBeNull();
    expect(spinnersIn(card)).toHaveLength(1);
  });

  it("keeps a single saving spinner, moving it to step 3 when restore is offered", () => {
    const { card, update } = renderBeats(makeOpenBatchSnapshot("saving").capture, {
      step: 3,
      steps: beatSteps("done", "done", "processing", "done"),
      primary: { cmd: null, label: "保存中…", enabled: false, processing: true },
      alt: null,
    });
    expect(spinnersIn(card)).toHaveLength(1);
    expect(screen.getByRole("button", { name: "保存中…" }).querySelector(".spin")).not.toBeNull();

    // Saving continues in the background while the footer offers restore.
    update({
      step: 4,
      steps: beatSteps("done", "done", "processing", "next"),
      primary: { cmd: "restore", label: "复原", enabled: true, processing: false, tone: "warn" },
      alt: null,
    });
    expect(spinnersIn(card)).toHaveLength(1);
    expect(card.querySelector(".beat--processing .beat__dot .spin")).not.toBeNull();
  });
});
