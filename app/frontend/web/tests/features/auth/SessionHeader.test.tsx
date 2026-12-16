import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { HeaderStatus } from "@src/app/HeaderStatus";
import { AccountMenu } from "@src/features/auth/AccountMenu";
import { useAuthStore } from "@src/features/auth/authStore";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot, makeSession, makeWatchSession } from "@tests/support/fixtures";
import { setupAppStore } from "@tests/support/store";

const store = setupAppStore();

function withLeaseHolder(holder: string) {
  const snapshot = makeBaseSnapshot();
  useAppStore.setState({ snapshot: { ...snapshot, operator: { ...snapshot.operator, holder_id: holder } } });
}

describe("read-only because the account is operated elsewhere", () => {
  it("shows the watch pill with a disabled 「在此处操作」 explaining when it frees up", () => {
    useAuthStore.setState({ session: makeWatchSession() });
    render(<HeaderStatus />);
    const pill = screen.getByTitle("只读观看 (本账号已在另一处登录)");
    expect(pill).toHaveTextContent("只读观看 (本账号已在另一处登录)");
    const button = within(pill).getByRole("button", { name: "在此处操作" });
    expect(button).toBeDisabled();
    expect(button.title).toMatch(/^账号 admin 正在另一处操作 \(登录于 \d\d:\d\d, 192\.168\.1\.23\)\. .*离线 5 分钟后可在此处操作\.$/);
  });

  it("describes an offline holder and updates its reason after release", () => {
    const session = makeWatchSession();
    session.occupied_by!.online = false;
    useAuthStore.setState({ session });
    render(<HeaderStatus />);
    const pill = screen.getByTitle("只读观看 (此前会话离线，操作权暂时保留)");
    const button = within(pill).getByRole("button", { name: "在此处操作" });
    expect(button).toBeDisabled();
    expect(button.title).toContain("此前会话已离线");
    act(() => useAuthStore.setState({ session: makeWatchSession({ account_free: true, occupied_by: null }) }));
    expect(screen.getByTitle("只读观看 (操作权已释放)")).toBeVisible();
    expect(button).toBeEnabled();
  });

  it("replaces the lease pill: watching is the reason, not another tab", () => {
    useAuthStore.setState({ session: makeWatchSession() });
    withLeaseHolder("other-tab");
    render(<HeaderStatus />);
    expect(screen.queryByRole("button", { name: "接管操作" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("status")).toHaveLength(1);
  });

  it("enables 「在此处操作」 once the seat is free and shows it busy while asking", async () => {
    const user = userEvent.setup();
    const occupy = vi.fn(async () => {});
    useAuthStore.setState({ session: makeWatchSession({ account_free: true, occupied_by: null }), occupy });
    render(<HeaderStatus />);
    const button = screen.getByRole("button", { name: "在此处操作" });
    expect(button).toBeEnabled();
    expect(button).toHaveAttribute("title", "在此处获得账号 admin 的操作权");
    await user.click(button);
    expect(occupy).toHaveBeenCalledOnce();

    act(() => useAuthStore.setState({ occupying: true }));
    expect(screen.getByRole("button", { name: "处理中…" })).toBeDisabled();
  });

  it("marks itself as needing a row of its own on narrow screens", () => {
    useAuthStore.setState({ session: makeWatchSession() });
    const { container } = render(<HeaderStatus />);
    expect(container.firstElementChild).toHaveAttribute("data-wide-status", "true");
  });

  it("keeps the lease pill for an operating session whose other tab holds the lease", () => {
    withLeaseHolder("other-tab");
    render(<HeaderStatus />);
    expect(screen.getByRole("button", { name: "接管操作" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "在此处操作" })).not.toBeInTheDocument();
    expect(store.claimControl).not.toHaveBeenCalled();
  });
});

describe("AccountMenu", () => {
  it("shows the account, this place's state and the session times", async () => {
    const user = userEvent.setup();
    render(<AccountMenu />);
    const trigger = screen.getByRole("button", { name: "admin · 管理员" });
    expect(trigger).toHaveTextContent("A");
    await user.click(trigger);
    const menu = screen.getByRole("menu");
    expect(menu).toHaveTextContent("管理员");
    expect(within(menu).getByText("操作中")).toBeVisible();
    expect(within(menu).getByText("登录时间").nextElementSibling).toHaveTextContent(/^(今天|昨天) \d\d:\d\d$/);
    expect(within(menu).getByText("到期时间").nextElementSibling).toHaveTextContent(/^(今天|明天) \d\d:\d\d$/);
  });

  it("asks before an operating place logs out, focusing the close button, and returns focus on cancel", async () => {
    const user = userEvent.setup();
    const logout = vi.fn(async () => {});
    useAuthStore.setState({ logout });
    render(<AccountMenu />);
    const trigger = screen.getByRole("button", { name: "admin · 管理员" });
    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));

    const dialog = screen.getByRole("alertdialog", { name: "退出登录?" });
    expect(dialog).toHaveTextContent("板端录制与遥操不会因此停止.");
    expect(within(dialog).getByRole("button", { name: "取消 (Esc)" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(logout).not.toHaveBeenCalled();

    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "退出登录" }));
    expect(logout).toHaveBeenCalledOnce();
  });

  it("hides only the initial close ring when the logout item is clicked, even after keyboard navigation", async () => {
    const user = userEvent.setup();
    render(<AccountMenu />);
    const trigger = screen.getByRole("button", { name: "admin · 管理员" });
    await user.tab();
    expect(trigger).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));

    const close = screen.getByRole("button", { name: "取消 (Esc)" });
    expect(close).toHaveFocus();
    expect(close).toHaveAttribute("data-pointer-initial");
    await user.keyboard("{ArrowLeft}");
    expect(close).toHaveFocus();
    expect(close).not.toHaveAttribute("data-pointer-initial");
    await user.keyboard("{Escape}");

    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));
    const reopened = screen.getByRole("button", { name: "取消 (Esc)" });
    expect(reopened).toHaveAttribute("data-pointer-initial");
    act(() => screen.getByRole("button", { name: "退出登录" }).focus());
    await user.tab({ shift: true });
    expect(reopened).toHaveFocus();
    expect(reopened).not.toHaveAttribute("data-pointer-initial");
  });

  it("keeps the close ring for keyboard selection after a mouse-opened menu, and Enter cancels", async () => {
    const user = userEvent.setup();
    const logout = vi.fn(async () => {});
    useAuthStore.setState({ logout });
    render(<AccountMenu />);
    const trigger = screen.getByRole("button", { name: "admin · 管理员" });
    await user.click(trigger);
    await user.keyboard("{ArrowDown}{Enter}");
    const close = screen.getByRole("button", { name: "取消 (Esc)" });
    expect(close).toHaveFocus();
    expect(close).not.toHaveAttribute("data-pointer-initial");
    await user.keyboard("{Enter}");
    expect(trigger).toHaveFocus();
    expect(logout).not.toHaveBeenCalled();
  });

  it("logs a watching place out without asking", async () => {
    const user = userEvent.setup();
    const logout = vi.fn(async () => {});
    useAuthStore.setState({ session: makeWatchSession(), logout });
    render(<AccountMenu />);
    await user.click(screen.getByRole("button", { name: "admin · 管理员" }));
    expect(within(screen.getByRole("menu")).getByText("只读观看")).toBeVisible();
    await user.click(screen.getByRole("menuitem", { name: "退出登录" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(logout).toHaveBeenCalledOnce();
  });

  it("is disabled and says so while logging out", () => {
    useAuthStore.setState({ session: makeSession(), loggingOut: true });
    render(<AccountMenu />);
    const trigger = screen.getByRole("button", { name: "正在退出登录…" });
    expect(trigger).toBeDisabled();
    expect(trigger).toHaveAttribute("aria-busy", "true");
    expect(trigger).toHaveTextContent("退出中…");
  });
});
