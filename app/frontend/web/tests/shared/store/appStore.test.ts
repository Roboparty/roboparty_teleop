import { afterEach, describe, expect, it, vi } from "vitest";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot } from "@tests/support/fixtures";

const initialState = useAppStore.getState();
const base = makeBaseSnapshot();

afterEach(() => useAppStore.setState(initialState, true));

describe("initial snapshot", () => {
  it("ignores a disposed connection's reply even at the same rev as the active connection", async () => {
    let finishFirst!: (response: Response) => void;
    const first = new Promise<Response>((resolve) => { finishFirst = resolve; });
    vi.stubGlobal("fetch", vi.fn().mockReturnValueOnce(first).mockResolvedValueOnce(Response.json(base)));
    vi.stubGlobal("WebSocket", class { close() {} });
    const { connect } = useAppStore.getState();
    const disconnectFirst = connect();
    disconnectFirst();
    const disconnectSecond = connect();
    try {
      await vi.waitFor(() => expect(useAppStore.getState().snapshot).toEqual(base));
      finishFirst(Response.json({ ...base, operator: { holder_id: "previous" } }));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(useAppStore.getState().snapshot).toEqual(base);
    } finally {
      disconnectSecond();
    }
  });
});

describe("sendCommand", () => {
  it("does not roll back newer stream state with an older HTTP snapshot", async () => {
    const receipt = { command_id: "c1", command: "follow", status: "accepted", rev: 2 };
    const stale = { ...base, rev: 2 };
    const fetchMock = vi.fn(async (url: string) => Response.json(url.endsWith("/state") ? stale : receipt));
    vi.stubGlobal("fetch", fetchMock);
    useAppStore.setState({ connection: "reconnecting", snapshot: base });

    await expect(useAppStore.getState().sendCommand("follow")).resolves.toEqual({ ok: true });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useAppStore.getState().snapshot).toBe(base);
  });

  it.each([
    { status: "failed", problem: "停止脚本失败", nextStep: "查看板端日志" },
    { status: "unknown", problem: "停止结果未知", nextStep: "请先重新检查" },
  ] as const)("returns a non-success result for a $status board-service receipt", async ({ status, problem, nextStep }) => {
    const command = "board_services_stop";
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      command_id: "stop-test",
      command,
      status,
      rev: 5,
      data: { status },
      error: { code: `BOARD_SERVICES_${status.toUpperCase()}`, object: "停止板端服务", problem, next_step: nextStep },
    })));
    useAppStore.setState({ connection: "connected" });

    await expect(useAppStore.getState().sendCommand(command)).resolves.toEqual({
      ok: false,
      status,
      error: `${problem} ${nextStep}`,
    });
  });
});
