import { expect, it, vi } from "vitest";
import { postCommand } from "../src/shared/api/client";
import { useAppStore } from "../src/shared/api/store";

vi.mock("../src/shared/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../src/shared/api/client")>()),
  postCommand: vi.fn(),
}));

it.each([
  { status: "failed", problem: "停止脚本失败", nextStep: "查看板端日志" },
  { status: "unknown", problem: "停止结果未知", nextStep: "请先重新检查" },
] as const)("returns a non-success result for a $status board-service receipt", async ({ status, problem, nextStep }) => {
  useAppStore.setState({ connection: "connected" });
  const command = "board_services_stop";
  vi.mocked(postCommand).mockResolvedValueOnce({
    kind: "ok",
    receipt: {
      command_id: "stop-test",
      command,
      status,
      rev: 5,
      data: { status },
      error: { code: `BOARD_SERVICES_${status.toUpperCase()}`, object: "停止板端服务", problem, next_step: nextStep },
    },
  });

  await expect(useAppStore.getState().sendCommand(command)).resolves.toEqual({
    ok: false,
    status,
    error: `${problem} ${nextStep}`,
  });
});
