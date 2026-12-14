import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BeatsCard } from "../src/features/capture/BeatsCard";
import { CapturePage } from "../src/features/capture/CapturePage";
import { useAppStore } from "../src/shared/store/appStore";
import { makeBaseSnapshot } from "./fixtures/capture";

const initialStore = useAppStore.getState();
const sendCommand = vi.fn<typeof initialStore.sendCommand>().mockResolvedValue({ ok: true });

function makeRecordingSnapshot() {
  const snapshot = makeBaseSnapshot();
  snapshot.capture.mode = "capturing";
  snapshot.capture.batch = { ...snapshot.capture.batch!, state: "open" };
  snapshot.capture.seg = {
    session_id: "s1", seq: 1, trial: false,
    elapsed_s: 2, elapsed_at_ms: Date.now(), running: true,
  };
  snapshot.capture.mark_enabled = true;
  return snapshot;
}

beforeEach(() => {
  sendCommand.mockClear();
  useAppStore.setState({ ...initialStore, snapshot: makeRecordingSnapshot(), sendCommand });
});

afterEach(() => {
  cleanup();
  useAppStore.setState(initialStore, true);
});

function renderCapture() {
  return render(<MemoryRouter><CapturePage /></MemoryRouter>);
}

describe("recording anomaly menu", () => {
  it("stays open for multiple selections and reflects the backend's selected tags", async () => {
    const user = userEvent.setup();
    renderCapture();
    const opener = screen.getByRole("button", { name: "标记异常" });
    await user.click(opener);
    await user.click(screen.getByRole("menuitemcheckbox", { name: "抖动" }));
    expect(sendCommand).toHaveBeenLastCalledWith("mark", { tag: "抖动", off: false }, { who: undefined });
    expect(screen.getByRole("menu", { name: "标记异常" })).toBeVisible();

    act(() => useAppStore.setState((state) => ({
      snapshot: { ...state.snapshot!, capture: { ...state.snapshot!.capture, marked_tags: ["抖动"] } },
    })));
    expect(screen.getByRole("menuitemcheckbox", { name: "抖动" })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("menuitemcheckbox", { name: "手滑" }));
    expect(sendCommand).toHaveBeenLastCalledWith("mark", { tag: "手滑", off: false }, { who: undefined });
    await user.click(screen.getByRole("menuitemcheckbox", { name: "抖动" }));
    expect(sendCommand).toHaveBeenLastCalledWith("mark", { tag: "抖动", off: true }, { who: undefined });

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("blocks recording shortcuts while the menu has focus and restores them on dismissal", async () => {
    const user = userEvent.setup();
    renderCapture();
    await user.click(screen.getByRole("button", { name: "标记异常" }));
    await user.keyboard("s");
    expect(sendCommand).not.toHaveBeenCalled();

    await user.keyboard("{Escape}s");
    expect(sendCommand).toHaveBeenCalledExactlyOnceWith("stop_save", {}, { who: "操作员 (键盘)" });
  });

  it("closes the menu when saving starts", async () => {
    const user = userEvent.setup();
    renderCapture();
    await user.click(screen.getByRole("button", { name: "标记异常" }));
    act(() => useAppStore.setState((state) => ({
      snapshot: { ...state.snapshot!, capture: { ...state.snapshot!.capture, mode: "saving" } },
    })));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "标记异常" })).not.toBeInTheDocument();
  });
});

describe("BeatsCard actions", () => {
  it.each([true, false])("respects primary_first=%s", (primaryFirst) => {
    const capture = makeRecordingSnapshot().capture;
    capture.beats = {
      ...capture.beats, primary_first: primaryFirst,
      primary: { cmd: "stop_save", label: "保存本段", enabled: true },
      alt: { cmd: "restore", label: "复原目标", enabled: true },
    };
    render(<BeatsCard capture={capture} onCommand={sendCommand} onOpenChangeWearer={vi.fn()} />);
    const actions = screen.getAllByRole("button", { name: /^(保存本段|复原目标)$/ }).map((button) => button.textContent);
    expect(actions).toEqual(primaryFirst ? ["保存本段", "复原目标"] : ["复原目标", "保存本段"]);
  });

  it("offers recovery and refresh when the command result is unknown", async () => {
    const user = userEvent.setup();
    const capture = makeRecordingSnapshot().capture;
    capture.result_unknown = true;
    capture.beats = {
      ...capture.beats,
      primary: { cmd: "stop_save", label: "保存本段", enabled: true },
      alt: { cmd: "restore", label: "复原目标", enabled: true },
    };
    render(<BeatsCard capture={capture} onCommand={sendCommand} onOpenChangeWearer={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "保存本段" })).not.toBeInTheDocument();
    const actions = screen.getAllByRole("button", { name: /^(复原目标|刷新状态)$/ });
    expect(actions.map((button) => button.textContent)).toEqual(["复原目标", "刷新状态"]);
    await user.click(actions[0]);
    expect(sendCommand).toHaveBeenLastCalledWith("restore");
    await user.click(actions[1]);
    expect(sendCommand).toHaveBeenLastCalledWith("refresh_status");
  });
});
