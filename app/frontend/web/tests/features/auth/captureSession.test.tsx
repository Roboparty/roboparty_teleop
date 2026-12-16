import { act, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useAuthStore } from "@src/features/auth/authStore";
import { CapturePage } from "@src/features/capture/CapturePage";
import { useAppStore } from "@src/shared/store/appStore";
import { makeOpenBatchSnapshot, makeWatchSession } from "@tests/support/fixtures";
import { renderInRouter } from "@tests/support/render";
import { setupAppStore } from "@tests/support/store";

const store = setupAppStore();

/** The capture page as a logged-in browser sees it (auth/design.md §6.2, §8). */
describe("capture page with a login session", () => {
  it("shows account lines in 最近操作 among the backend's entries, from source 账号", () => {
    renderInRouter(<CapturePage />);
    act(() => useAppStore.getState().appendPageLog("warn", "账号 admin 已在另一处开始操作 (192.168.1.23). 本处转为只读观看.", "账号"));
    const log = screen.getByRole("log");
    const rows = within(log).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".lg-who")?.textContent)).toEqual(["账号", "系统"]);
    expect(rows[0]).toHaveClass("lg-row--warn");
    expect(rows[0]).toHaveTextContent("本处转为只读观看.");
  });

  it("ignores capture shortcuts while only watching", () => {
    useAppStore.setState({ snapshot: makeOpenBatchSnapshot("ready") });
    renderInRouter(<CapturePage />);
    act(() => useAuthStore.setState({ session: makeWatchSession() }));
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).not.toHaveBeenCalled();

    act(() => useAuthStore.setState({ session: { ...makeWatchSession(), mode: "active", occupied_by: null } }));
    fireEvent.keyDown(window, { key: "a" });
    expect(store.sendCommand).toHaveBeenCalledExactlyOnceWith("follow", {}, { who: "操作员 (键盘)" });
  });
});
