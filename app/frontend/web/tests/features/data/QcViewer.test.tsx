import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ViewerFrame } from "@src/features/data/QcViewer";
import "@src/features/data/data.css";
import fixtures from "./fixtures.json";

describe("native QC viewer", () => {
  it("expands the iframe inside its flex workspace", () => {
    render(<section className="qc-view"><ViewerFrame replay={{
      ...fixtures.qc.replay, state: "ready", mock: false, iframe_url: "/replay/test/viewer/",
    }} /></section>);
    const frame = screen.getByTitle("Rerun 离线回放查看器");
    expect(frame).toHaveAttribute("src", "/replay/test/viewer/");
    const style = getComputedStyle(frame);
    expect(style.display).toBe("block");
    expect(style.flexGrow).toBe("1");
    expect(style.flexShrink).toBe("1");
    expect(style.minHeight).toBe("0");
    expect(style.width).toBe("100%");
    expect(style.borderTopWidth).toBe("0px");
  });

  it("does not create an iframe before a viewer URL is available", () => {
    const { container } = render(<ViewerFrame replay={{
      ...fixtures.qc.replay, state: "opening", iframe_url: null,
    }} />);
    expect(container.querySelector("iframe")).toBeNull();
  });
});
