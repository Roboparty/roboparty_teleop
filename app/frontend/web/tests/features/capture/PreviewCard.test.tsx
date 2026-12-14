import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PreviewView } from "@src/shared/api/generated/ws-stream";
import { PreviewCard } from "@src/features/capture/PreviewCard";
import { makeBaseSnapshot, makePreview } from "@tests/support/fixtures";

function renderPreview(preview: PreviewView) {
  render(
    <PreviewCard
      preview={preview} telemetry={makeBaseSnapshot().capture.telemetry}
      verify={false} capturing={false} isFullscreen={false}
      onOpenModal={vi.fn()} onToggleFullscreen={vi.fn()}
    />,
  );
}

const viser = () => screen.queryByTitle("Viser 只读实时预览");
const demoDiagram = () => screen.queryByRole("img", { name: "人体骨架与机器人目标示意" });

describe("PreviewCard", () => {
  it("loads the standby Viser iframe before any input device connects", () => {
    renderPreview(makePreview({ available: true, url: "/preview/?src=standby_1234", state: "running", error: "" }));
    expect(viser()).toHaveAttribute("src", "/preview/?src=standby_1234");
    expect(screen.getByText("尚未连接输入设备, 暂无人体数据")).toBeInTheDocument();
    expect(demoDiagram()).not.toBeInTheDocument();
  });

  it("shows a loading placeholder while the 3D preview starts", () => {
    renderPreview(makePreview({ state: "starting", error: "" }));
    expect(screen.getByText("正在加载 3D 预览…")).toBeInTheDocument();
    expect(viser()).not.toBeInTheDocument();
    expect(demoDiagram()).not.toBeInTheDocument();
  });

  it("reports a failed 3D preview with its error", () => {
    renderPreview(makePreview({ state: "failed", error: "无法打开待机预览日志" }));
    expect(screen.getByText("3D 预览启动失败")).toBeInTheDocument();
    expect(screen.getByText("无法打开待机预览日志")).toBeInTheDocument();
  });

  it("names the connected device while waiting for human data", () => {
    renderPreview(makePreview({ available: true, url: "/preview/?src=run_abcd", publish_off: true, device: "PICO" }));
    expect(viser()).toHaveAttribute("src", "/preview/?src=run_abcd");
    expect(screen.getByText("PICO 已连接, 暂无人体数据")).toBeInTheDocument();
    expect(screen.getByText(/发布许可已关闭/)).toBeInTheDocument();
  });
});
