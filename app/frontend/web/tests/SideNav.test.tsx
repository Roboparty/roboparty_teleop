import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { SideNav, type NavItem } from "../src/app/SideNav";

const ITEMS: NavItem[] = [
  { id: "capture", label: "采集", to: "/capture", icon: "navCapture" },
  { id: "data", label: "数据", to: "/data", icon: "navData" },
  { id: "settings", label: "设置", to: "/settings", icon: "navSettings" },
];

describe("SideNav", () => {
  it("starts collapsed, expands on mouse enter, and collapses after 80ms delay on mouse leave", () => {
    vi.useFakeTimers();
    try {
      render(
        <MemoryRouter initialEntries={["/capture"]}>
          <SideNav items={ITEMS} currentId="capture" />
        </MemoryRouter>,
      );

      const aside = document.getElementById("side-nav")!;
      expect(aside).toHaveAttribute("data-collapsed", "true");

      // Active link has aria-current="page" and title tooltip.
      const captureLink = screen.getByRole("link", { name: "采集" });
      expect(captureLink).toHaveAttribute("aria-current", "page");
      expect(captureLink).toHaveAttribute("title", "采集");

      fireEvent.pointerEnter(aside, { pointerType: "mouse" });
      expect(aside).toHaveAttribute("data-collapsed", "false");

      fireEvent.pointerLeave(aside, { pointerType: "mouse" });
      expect(aside).toHaveAttribute("data-collapsed", "false");

      act(() => {
        vi.advanceTimersByTime(80);
      });
      expect(aside).toHaveAttribute("data-collapsed", "true");
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not expand on touch pointerenter and collapses immediately on Escape", () => {
    render(
      <MemoryRouter initialEntries={["/data"]}>
        <SideNav items={ITEMS} currentId="data" />
      </MemoryRouter>,
    );
    const aside = document.getElementById("side-nav")!;
    fireEvent.pointerEnter(aside, { pointerType: "touch" });
    expect(aside).toHaveAttribute("data-collapsed", "true");

    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    expect(aside).toHaveAttribute("data-collapsed", "false");

    fireEvent.keyDown(aside, { key: "Escape" });
    expect(aside).toHaveAttribute("data-collapsed", "true");
  });

  it("clamps dynamically measured expanded width to at least 120px", () => {
    render(
      <MemoryRouter initialEntries={["/capture"]}>
        <SideNav items={ITEMS} currentId="capture" />
      </MemoryRouter>,
    );
    const aside = document.getElementById("side-nav")!;
    expect(aside.style.getPropertyValue("--rp-side-nav-width")).toBe("120px");
  });
});
