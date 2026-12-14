import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HeaderStatus } from "../src/app/HeaderStatus";
import { useAppStore } from "../src/shared/store/appStore";
import { makeBaseSnapshot } from "./fixtures/capture";

const initialStore = useAppStore.getState();

beforeEach(() => {
  useAppStore.setState({
    ...initialStore, clientId: "cli-test", connection: "connected", snapshot: makeBaseSnapshot(),
  });
});

afterEach(() => {
  cleanup();
  useAppStore.setState(initialStore, true);
});

describe("HeaderStatus", () => {
  it("reacts to connection changes without a parent rerender", () => {
    render(<HeaderStatus />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    act(() => useAppStore.setState({ connection: "connecting" }));
    expect(screen.getByRole("status")).toHaveTextContent("正在连接后端…");
    act(() => useAppStore.setState({ connection: "reconnecting" }));
    expect(screen.getByRole("status")).toHaveTextContent("后端连接中断, 正在重连…");
    act(() => useAppStore.setState({ connection: "connected" }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("reflects control ownership and forwards a claim to the store", () => {
    const claimControl = vi.fn<typeof initialStore.claimControl>().mockResolvedValue(undefined);
    const snapshot = makeBaseSnapshot();
    useAppStore.setState({ claimControl });
    render(<HeaderStatus />);
    expect(screen.queryByRole("button", { name: "接管操作" })).not.toBeInTheDocument();

    act(() => useAppStore.setState({
      snapshot: { ...snapshot, operator: { ...snapshot.operator, holder_id: "other" } },
    }));
    expect(screen.getByRole("status")).toHaveTextContent("只读观看");
    fireEvent.click(screen.getByRole("button", { name: "接管操作" }));
    expect(claimControl).toHaveBeenCalledExactlyOnceWith();

    act(() => useAppStore.setState({ snapshot }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "接管操作" })).not.toBeInTheDocument();
    act(() => useAppStore.setState({ clientId: "new-client" }));
    expect(screen.getByRole("status")).toHaveTextContent("只读观看");
  });

  it("updates the mock badge from snapshot changes", () => {
    render(<HeaderStatus />);
    expect(screen.getByText("模拟模式")).toHaveAttribute("title", "当前以模拟适配器运行, 不连接实机机器人");
    act(() => useAppStore.setState({ snapshot: { ...makeBaseSnapshot(), mock_mode: false } }));
    expect(screen.queryByText("模拟模式")).not.toBeInTheDocument();
    act(() => useAppStore.setState({ snapshot: makeBaseSnapshot() }));
    expect(screen.getByText("模拟模式")).toBeInTheDocument();
  });

  it("tolerates an absent snapshot and an unclaimed operator", () => {
    useAppStore.setState({ snapshot: null });
    render(<HeaderStatus />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByText("模拟模式")).not.toBeInTheDocument();
    const snapshot = makeBaseSnapshot();
    act(() => useAppStore.setState({
      snapshot: { ...snapshot, operator: { ...snapshot.operator, holder_id: null } },
    }));
    expect(screen.queryByRole("button", { name: "接管操作" })).not.toBeInTheDocument();
  });

  it("renders nothing when connected with control and no mock mode", () => {
    useAppStore.setState({ snapshot: { ...makeBaseSnapshot(), mock_mode: false } });
    const { container } = render(<HeaderStatus />);
    expect(container).toBeEmptyDOMElement();
  });

  it("groups simultaneous statuses and preserves their full descriptions", () => {
    const snapshot = makeBaseSnapshot();
    const claimControl = vi.fn<typeof initialStore.claimControl>().mockResolvedValue(undefined);
    useAppStore.setState({
      connection: "reconnecting",
      snapshot: { ...snapshot, operator: { ...snapshot.operator, holder_id: "other" } },
      claimControl,
    });
    render(<HeaderStatus />);
    const connection = screen.getByTitle("后端连接中断, 正在重连…");
    const control = screen.getByTitle("只读观看 (另一窗口持有操作权)");
    const badge = screen.getByText("模拟模式");
    expect(connection).toHaveAttribute("role", "status");
    expect(control).toHaveAttribute("role", "status");
    expect(connection.parentElement).toBe(control.parentElement);
    expect(badge.parentElement).toBe(control.parentElement);
    expect(control).toHaveTextContent("只读观看 (另一窗口持有操作权)");
    fireEvent.click(screen.getByRole("button", { name: "接管操作" }));
    expect(claimControl).toHaveBeenCalledExactlyOnceWith();
  });
});
