import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "@src/app/App";
import { useAuthStore } from "@src/features/auth/authStore";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot, makeSession, makeTasksSummary, makeWatchSession } from "@tests/support/fixtures";

const initialAuth = useAuthStore.getState();
const initialApp = useAppStore.getState();
const originalTitle = document.title;

function Location() {
  const { pathname, search } = useLocation();
  return <div data-testid="location">{pathname + search}</div>;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
      <Location />
    </MemoryRouter>,
  );
}

const location = () => screen.getByTestId("location").textContent;
const json = (body: unknown, status = 200) => Response.json(body, { status });

beforeEach(() => {
  window.localStorage.clear();
  useAuthStore.setState({ ...initialAuth, status: "anonymous" }, true);
  useAppStore.setState({ ...initialApp, connect: vi.fn(() => () => {}) }, true);
});
afterEach(() => {
  useAuthStore.setState(initialAuth, true);
  useAppStore.setState(initialApp, true);
  document.title = originalTitle;
  vi.useRealTimers();
});

describe("login gate", () => {
  it("sends a visitor to the login page and remembers where they were going", () => {
    renderAt("/data?batch=b1");
    expect(location()).toBe("/login?next=%2Fdata%3Fbatch%3Db1");
    expect(screen.getByRole("heading", { name: "RoboParty 数采平台" })).toBeVisible();
    expect(document.title).toBe("登录 · RoboParty 数采平台");
  });

  it("renders nothing until the saved session has been checked", () => {
    useAuthStore.setState({ status: "unknown" });
    const { container } = renderAt("/capture");
    expect(location()).toBe("/capture");
    expect(container.querySelector("main")).toBeNull();
  });

  it("passes on the reason the session ended", () => {
    useAuthStore.setState({ leaveReason: "kicked" });
    renderAt("/settings");
    expect(location()).toBe("/login?reason=kicked&next=%2Fsettings");
    expect(screen.getByRole("status")).toHaveTextContent("当前登录已被服务端下线, 请重新登录.");
  });

  // Without a usable `next` the user goes home: "/", where the backend's `tasks.home` picks the page.
  it.each([
    ["/login?next=%2Fdata", "/data"],
    ["/login", "/"],
    ["/login?next=https%3A%2F%2Fevil.example", "/"],
    ["/login?next=%2F%2Fevil.example", "/"],
    ["/login?next=%2Flogin", "/"],
  ])("goes from %s straight on to %s once logged in", (path, target) => {
    useAuthStore.setState({ status: "authenticated", session: makeSession() });
    renderAt(path);
    expect(location()).toBe(target);
  });

  it.each([
    ["tasks", "/tasks"],
    ["capture", "/capture"],
  ] as const)("lands home on the backend's %s page once the first snapshot arrives", (home, target) => {
    useAuthStore.setState({ status: "authenticated", session: makeSession() });
    useAppStore.setState({ snapshot: { ...makeBaseSnapshot(), tasks: makeTasksSummary({ home }) } });
    renderAt("/login");
    expect(location()).toBe(target);
  });
});

describe("login page", () => {
  it.each([
    ["expired", "登录已过期, 请重新登录.", false],
    ["logout", "已退出登录.", false],
    ["kicked", "当前登录已被服务端下线, 请重新登录.", true],
    ["unavailable", "无法连接后端服务, 暂时无法恢复登录. 请确认后端已启动后刷新页面重试.", true],
  ])("shows the %s notice", (reason, text, warn) => {
    renderAt(`/login?reason=${reason}`);
    const notice = screen.getByRole("status");
    expect(notice).toHaveTextContent(text);
    expect(notice.className.includes("noticeWarn")).toBe(warn);
  });

  it("ignores an unknown reason", () => {
    renderAt("/login?reason=whatever");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("validates both fields in order and clears an error on edit", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/login");
    const account = screen.getByLabelText("账号");
    const password = screen.getByLabelText("密码");
    expect(account).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(screen.getByText("请输入账号")).toBeVisible();
    expect(account).toHaveAttribute("aria-invalid", "true");
    expect(account).toHaveFocus();

    await user.type(account, "  admin ");
    expect(screen.queryByText("请输入账号")).not.toBeInTheDocument();
    await user.keyboard("{Enter}");
    expect(screen.getByText("请输入密码")).toBeVisible();
    expect(password).toHaveFocus();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("clears the password and refocuses it after wrong credentials", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({
      code: "AUTH_INVALID_CREDENTIALS", object: "账号", problem: "账号或密码错误.", next_step: "请检查后重试.",
    }, 401)));
    renderAt("/login");
    await user.type(screen.getByLabelText("账号"), "admin");
    await user.type(screen.getByLabelText("密码"), "nope{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("账号或密码错误. 请检查后重试.");
    expect(screen.getByLabelText("密码")).toHaveValue("");
    expect(screen.getByLabelText("密码")).toHaveFocus();
    await user.type(screen.getByLabelText("密码"), "x");
    // Emptied on edit; an empty alert is hidden, so it leaves the accessibility tree.
    expect(screen.getByRole("alert", { hidden: true })).toBeEmptyDOMElement();
  });

  it("keeps the input when the backend cannot be reached", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    renderAt("/login");
    await user.type(screen.getByLabelText("账号"), "admin");
    await user.type(screen.getByLabelText("密码"), "admin{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("无法连接后端服务. 请确认后端已启动后重试.");
    expect(screen.getByLabelText("密码")).toHaveValue("admin");
  });

  it("is busy and read-only while submitting, then enters the wanted page", async () => {
    const user = userEvent.setup();
    let reply!: (r: Response) => void;
    const fetchMock = vi.fn().mockReturnValue(new Promise<Response>((r) => { reply = r; }));
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/login?next=%2Fsettings");
    await user.type(screen.getByLabelText("账号"), " admin ");
    await user.type(screen.getByLabelText("密码"), "admin{Enter}");
    const busy = screen.getByRole("button", { name: "登录中…" });
    expect(busy).toBeDisabled();
    expect(screen.getByLabelText("密码")).toHaveAttribute("readonly");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ username: "admin", password: "admin" });

    await act(async () => reply(json(makeSession())));
    expect(location()).toBe("/settings");
    expect(window.localStorage.getItem("rp_app_last_account")).toBe("admin");
    expect(useAppStore.getState().pageLog.map((e) => e.text)).toEqual(["已登录 admin."]);
  });

  it("prefills the last account and starts at the password", () => {
    window.localStorage.setItem("rp_app_last_account", "admin");
    renderAt("/login");
    expect(screen.getByLabelText("账号")).toHaveValue("admin");
    expect(screen.getByLabelText("密码")).toHaveFocus();
  });

  it("toggles password visibility and hints at caps lock", async () => {
    const user = userEvent.setup();
    renderAt("/login");
    const password = screen.getByLabelText("密码");
    await user.click(screen.getByRole("button", { name: "显示密码" }));
    expect(password).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "隐藏密码" })).toHaveAttribute("aria-pressed", "true");
    expect(password).toHaveFocus();

    fireEvent.keyDown(password, { key: "A", getModifierState: (k: string) => k === "CapsLock" });
    const keyEvent = new KeyboardEvent("keydown", { key: "A", bubbles: true });
    Object.defineProperty(keyEvent, "getModifierState", { value: (k: string) => k === "CapsLock" });
    act(() => void password.dispatchEvent(keyEvent));
    expect(screen.getByText("大写锁定已开启")).toBeVisible();
    expect(password).toHaveAccessibleDescription("大写锁定已开启");
    fireEvent.blur(password);
    expect(screen.queryByText("大写锁定已开启")).not.toBeInTheDocument();
  });
});

describe("account already in use", () => {
  async function loginAsWatcher(user: ReturnType<typeof userEvent.setup>, fetchMock = vi.fn(), session = makeWatchSession()) {
    fetchMock.mockResolvedValueOnce(json(session));
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/login?next=%2Fdata");
    await user.type(screen.getByLabelText("账号"), "admin");
    await user.type(screen.getByLabelText("密码"), "admin{Enter}");
    return screen.findByRole("dialog");
  }

  it("asks before entering read-only and describes the other place", async () => {
    const user = userEvent.setup();
    const dialog = await loginAsWatcher(user);
    expect(dialog).toHaveAccessibleName("账号 admin 已在另一处登录");
    expect(dialog).toHaveTextContent("离线 5 分钟后, 可在顶部栏点「在此处操作」.");
    expect(within(dialog).getByText("192.168.1.23 · Chrome · Windows")).toBeVisible();
    expect(within(dialog).getByText("在线")).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "只读进入" })).toHaveFocus();
    expect(location()).toBe("/login?next=%2Fdata");

    await user.click(within(dialog).getByRole("button", { name: "只读进入" }));
    expect(location()).toBe("/data");
    expect(useAuthStore.getState().session?.mode).toBe("watch");
    expect(useAppStore.getState().pageLog[0]).toMatchObject({
      level: "warn", text: "账号 admin 已在另一处登录 (192.168.1.23). 本处为只读观看.",
    });
  });

  it("explains an offline holder without suggesting another page is online", async () => {
    const session = makeWatchSession();
    session.occupied_by!.online = false;
    session.occupied_by!.last_seen_at = new Date(Date.now() - 120_000).toISOString();
    const dialog = await loginAsWatcher(userEvent.setup(), vi.fn(), session);
    expect(dialog).toHaveAccessibleName("账号 admin 的此前会话已离线");
    expect(dialog).toHaveTextContent("操作权仍在离线保留期内");
    expect(dialog).not.toHaveTextContent("已在另一处登录");
  });

  it("refreshes the pending dialog when the offline seat is released", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    const dialog = await loginAsWatcher(user, fetchMock);
    fetchMock.mockResolvedValue(json(makeWatchSession({ account_free: true, occupied_by: null, release_reason: "offline" })));
    await waitFor(() => expect(dialog).toHaveAccessibleName("账号 admin 的操作权已释放"), { timeout: 2500 });
    expect(dialog).toHaveTextContent("进入页面后，可在顶部栏点击「在此处操作」");
    expect(fetchMock).toHaveBeenLastCalledWith("/api/v1/auth/session", expect.objectContaining({ method: "GET" }));
    await user.click(within(dialog).getByRole("button", { name: "进入页面" }));
    expect(location()).toBe("/data");
    expect(useAuthStore.getState().session?.account_free).toBe(true);
    // The dialog's session polling stops; only count those polls, since /data itself now loads its list.
    const sessionPolls = () => fetchMock.mock.calls.filter(([url]) => String(url) === "/api/v1/auth/session").length;
    const polls = sessionPolls();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1100)); });
    expect(sessionPolls()).toBe(polls);
  });

  it("keeps a failed refresh visible and leaves the dialog when the session expires", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    const dialog = await loginAsWatcher(user, fetchMock);
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("无法更新账号占用状态"), { timeout: 2500 });
    fetchMock.mockResolvedValueOnce(json({ code: "AUTH_SESSION_EXPIRED" }, 401));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), { timeout: 2500 });
    expect(screen.getByRole("alert")).toHaveTextContent("登录状态已变化，请重新登录。");
    expect(screen.getByLabelText("密码")).toHaveValue("");
  });

  it("finishes logout before allowing a new login to replace the cookie", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    const dialog = await loginAsWatcher(user, fetchMock);
    let finishLogout!: (response: Response) => void;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => { finishLogout = resolve; }));
    fireEvent.click(within(dialog).getByRole("button", { name: /^换个账号$/ }));
    expect(screen.getByRole("button", { name: "登录中…" })).toBeDisabled();
    expect(screen.getByLabelText("密码")).toHaveAttribute("readonly");
    await act(async () => finishLogout(new Response(null, { status: 204 })));
    expect(screen.getByRole("button", { name: "登录" })).toBeEnabled();
  });

  it.each(["换个账号 button", "close button", "Escape"])("drops the read-only session via %s", async (how) => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    const dialog = await loginAsWatcher(user, fetchMock);
    if (how === "Escape") await user.keyboard("{Escape}");
    else await user.click(within(dialog).getAllByRole("button", { name: /换个账号/ })[how === "close button" ? 0 : 1]);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenLastCalledWith("/api/v1/auth/logout", expect.objectContaining({ method: "POST" }));
    expect(useAuthStore.getState().status).toBe("anonymous");
    expect(screen.getByLabelText("密码")).toHaveValue("");
    expect(screen.getByLabelText("账号")).toHaveFocus();
  });
});
