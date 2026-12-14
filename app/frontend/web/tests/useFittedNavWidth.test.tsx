import { useRef } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFittedNavWidth } from "../src/app/useFittedNavWidth";
import styles from "../src/app/SideNav.module.css";

const LABELS = ["采集", "数据", "设置"];
const originalFonts = Object.getOwnPropertyDescriptor(document, "fonts");

function WidthHarness({ labels = LABELS }: { labels?: readonly string[] }) {
  const ref = useRef<HTMLElement | null>(null);
  useFittedNavWidth(ref, labels, styles.probe);
  // The real side-nav root class supplies the geometry tokens the hook reads.
  return <aside ref={ref} className={styles.sideNav} data-testid="nav-root" />;
}

function deferFonts() {
  let resolve!: () => void;
  const ready = new Promise<void>((done) => { resolve = done; });
  Object.defineProperty(document, "fonts", { configurable: true, value: { ready } });
  return async () => act(async () => { resolve(); await ready; });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  if (originalFonts) Object.defineProperty(document, "fonts", originalFonts);
  else Reflect.deleteProperty(document, "fonts");
});

describe("useFittedNavWidth", () => {
  it("measures the widest label, rounds up, and removes the measuring element", () => {
    const widths: Record<string, number> = { 采集: 28, 数据: 46.1, 设置: 32 };
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return new DOMRect(0, 0, widths[this.textContent ?? ""] ?? 0, 22);
    });
    render(<WidthHarness />);
    const root = screen.getByTestId("nav-root");
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("127px");
    expect(root.querySelector(`.${styles.probe}`)).toBeNull();
  });

  it("clamps width and recalculates from current measurements and tokens on resize", () => {
    let width = 0;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => new DOMRect(0, 0, width, 22));
    render(<WidthHarness />);
    const root = screen.getByTestId("nav-root");
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("120px");
    width = 600;
    fireEvent(window, new Event("resize"));
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("240px");
    root.style.setProperty("--rp-side-nav-max-width", "200px");
    fireEvent(window, new Event("resize"));
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("200px");
    width = 65;
    fireEvent(window, new Event("resize"));
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("145px");
  });

  it("remeasures when labels change", () => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return new DOMRect(0, 0, this.textContent === "较长的栏目名称" ? 100 : 28, 22);
    });
    const { rerender } = render(<WidthHarness />);
    expect(screen.getByTestId("nav-root").style.getPropertyValue("--rp-side-nav-width")).toBe("120px");
    rerender(<WidthHarness labels={["较长的栏目名称"]} />);
    expect(screen.getByTestId("nav-root").style.getPropertyValue("--rp-side-nav-width")).toBe("180px");
  });

  it("remeasures when fonts finish loading", async () => {
    const finishFonts = deferFonts();
    let width = 28;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() => new DOMRect(0, 0, width, 22));
    render(<WidthHarness />);
    const root = screen.getByTestId("nav-root");
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("120px");
    width = 65;
    await finishFonts();
    expect(root.style.getPropertyValue("--rp-side-nav-width")).toBe("145px");
  });

  it("removes its resize listener on unmount", () => {
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");
    const { unmount } = render(<WidthHarness />);
    const listener = add.mock.calls.find(([event]) => event === "resize")?.[1];
    expect(listener).toBeTypeOf("function");
    unmount();
    expect(remove).toHaveBeenCalledWith("resize", listener);
  });

  it("does not touch detached DOM when fonts resolve after unmount", async () => {
    const finishFonts = deferFonts();
    const { unmount } = render(<WidthHarness />);
    const root = screen.getByTestId("nav-root");
    unmount();
    const append = vi.spyOn(root, "append");
    await finishFonts();
    expect(append).not.toHaveBeenCalled();
  });
});
