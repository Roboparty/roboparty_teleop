import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { AppRoutes } from "@src/app/App";
import { useAppStore, type PendingConfirmDialog } from "@src/shared/store/appStore";
import { setupAppStore } from "@tests/support/store";

const store = setupAppStore();
const originalTitle = document.title;

function makeConfirmation(): PendingConfirmDialog {
  return {
    cmd: "board_services_stop",
    args: { force: true },
    who: "操作员 (页面)",
    prompt: {
      code: "CONFIRM_REQUIRED", rev: 10, token: "confirm-token",
      title: "停止板端服务", text: "请确认现场已安全停止", confirm_label: "确认停止",
    },
  };
}

afterEach(() => {
  document.title = originalTitle;
});

function renderRoute(path = "/settings") {
  return render(<MemoryRouter initialEntries={[path]}><AppRoutes /></MemoryRouter>);
}

describe("application command confirmation", () => {
  it.each(["/settings", "/data"])("is available on %s and restores focus after Escape", async (path) => {
    const user = userEvent.setup();
    renderRoute(path);
    const opener = screen.getByRole("link", { name: "RoboParty, 返回采集" });
    opener.focus();
    act(() => useAppStore.setState({ confirmDialog: makeConfirmation() }));
    expect(screen.getByRole("alertdialog", { name: "停止板端服务" })).toBeVisible();
    expect(screen.getByRole("button", { name: "取消 (Esc)" })).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(useAppStore.getState().confirmDialog).toBeNull();
    expect(store.sendCommand).not.toHaveBeenCalled();
    expect(opener).toHaveFocus();
  });

  it.each([undefined, "resolve_board_stop"])("forwards the token and operator with resolver %s", async (resolveCmd) => {
    const user = userEvent.setup();
    renderRoute();
    const pending = makeConfirmation();
    pending.prompt.resolve_cmd = resolveCmd;
    act(() => useAppStore.setState({ confirmDialog: pending }));
    await user.click(screen.getByRole("button", { name: "确认停止" }));
    expect(store.sendCommand).toHaveBeenCalledExactlyOnceWith(
      resolveCmd || pending.cmd, resolveCmd ? {} : pending.args,
      { confirmToken: "confirm-token", who: "操作员 (页面)" },
    );
    expect(useAppStore.getState().confirmDialog).toBeNull();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("suspends capture shortcuts until confirmation is dismissed", async () => {
    const user = userEvent.setup();
    renderRoute("/capture");
    act(() => useAppStore.setState({ confirmDialog: makeConfirmation() }));
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).toHaveBeenCalledExactlyOnceWith("follow", {}, { who: "操作员 (键盘)" });
  });
});
