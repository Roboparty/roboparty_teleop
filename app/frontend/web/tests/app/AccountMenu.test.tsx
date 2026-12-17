import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AccountMenu } from "@src/app/AccountMenu";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot, makeTasksSummary } from "@tests/support/fixtures";
import { setupAppStore } from "@tests/support/store";

setupAppStore();

describe("AccountMenu", () => {
  it("shows the mock account and its details in the menu", async () => {
    const user = userEvent.setup();
    render(<AccountMenu />);
    expect(screen.getByText("模拟账号")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "账号: 张晓" }));
    expect(screen.getByText("op_zhangxiao")).toBeInTheDocument();
    expect(screen.getByText("station-01")).toBeInTheDocument();
    // Sync status is shown in the task overview bar only, not repeated in the menu.
    expect(screen.queryByText("已同步 12:03")).not.toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /退出登录/ })).toHaveAttribute("aria-disabled", "true");
  });

  it("shows 未登录 when signed out and nothing before the first snapshot", () => {
    useAppStore.setState({ snapshot: null });
    const { container } = render(<AccountMenu />);
    expect(container).toBeEmptyDOMElement();
    const snap = makeBaseSnapshot();
    act(() =>
      useAppStore.setState({
        snapshot: { ...snap, tasks: makeTasksSummary({ account: { state: "signed_out", account: null, station_id: "s", mock: false } }) },
      }),
    );
    expect(screen.getByText("未登录")).toBeInTheDocument();
    expect(screen.queryByText("模拟账号")).not.toBeInTheDocument();
  });
});
