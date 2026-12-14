import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SideNav } from "../src/app/SideNav";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function renderNav() {
  return render(
    <MemoryRouter initialEntries={["/capture"]}>
      <SideNav />
    </MemoryRouter>,
  );
}

function focusWithKeyboard(link: HTMLElement) {
  // jsdom does not track the input modality used by :focus-visible.
  vi.spyOn(link, "matches").mockImplementation((selector) => selector === ":focus-visible");
  act(() => link.focus());
}

describe("SideNav", () => {
  it("starts collapsed, expands on mouse enter, and collapses after 80ms delay on mouse leave", () => {
    vi.useFakeTimers();
    renderNav();
    const aside = screen.getByRole("complementary");
    expect(aside).toHaveAttribute("data-collapsed", "true");

    const captureLink = screen.getByRole("link", { name: "采集" });
    expect(captureLink).toHaveAttribute("aria-current", "page");
    expect(captureLink).toHaveAttribute("title", "采集");

    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    expect(aside).toHaveAttribute("data-collapsed", "false");
    fireEvent.pointerLeave(aside, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(79));
    expect(aside).toHaveAttribute("data-collapsed", "false");
    act(() => vi.advanceTimersByTime(1));
    expect(aside).toHaveAttribute("data-collapsed", "true");
  });

  it("does not expand on touch pointerenter and collapses immediately on Escape", () => {
    render(
      <MemoryRouter initialEntries={["/data"]}>
        <SideNav />
      </MemoryRouter>,
    );
    const aside = screen.getByRole("complementary");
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
        <SideNav />
      </MemoryRouter>,
    );
    const aside = screen.getByRole("complementary");
    expect(aside.style.getPropertyValue("--rp-side-nav-width")).toBe("120px");
  });

  it("cancels a pending collapse when the pointer returns", () => {
    vi.useFakeTimers();
    renderNav();
    const aside = screen.getByRole("complementary");
    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    fireEvent.pointerLeave(aside, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(40));
    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(80));
    expect(aside).toHaveAttribute("data-collapsed", "false");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("expands on keyboard focus and cancels a pending collapse", () => {
    vi.useFakeTimers();
    renderNav();
    const aside = screen.getByRole("complementary");
    const link = screen.getByRole("link", { name: "采集" });
    vi.spyOn(link, "matches").mockImplementation((selector) => selector === ":focus-visible");
    fireEvent.focus(link);
    expect(aside).toHaveAttribute("data-collapsed", "false");
    fireEvent.blur(link);
    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    fireEvent.pointerLeave(aside, { pointerType: "mouse" });
    expect(vi.getTimerCount()).toBe(1);
    fireEvent.focus(link);
    act(() => vi.advanceTimersByTime(80));
    expect(aside).toHaveAttribute("data-collapsed", "false");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps expanded when the pointer leaves while keyboard focus stays inside", () => {
    vi.useFakeTimers();
    renderNav();
    const aside = screen.getByRole("complementary");
    focusWithKeyboard(screen.getByRole("link", { name: "采集" }));
    fireEvent.pointerLeave(aside, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(80));
    expect(aside).toHaveAttribute("data-collapsed", "false");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps expanded while keyboard focus moves between nav items", () => {
    renderNav();
    const aside = screen.getByRole("complementary");
    focusWithKeyboard(screen.getByRole("link", { name: "采集" }));
    focusWithKeyboard(screen.getByRole("link", { name: "数据" }));
    expect(aside).toHaveAttribute("data-collapsed", "false");
  });

  it.each([false, true])("preserves expansion on focus exit only while hovered (%s)", (hovered) => {
    renderNav();
    const aside = screen.getByRole("complementary");
    const link = screen.getByRole("link", { name: "采集" });
    focusWithKeyboard(link);
    vi.spyOn(aside, "matches").mockImplementation((selector) => selector === ":hover" && hovered);
    act(() => link.blur());
    expect(aside).toHaveAttribute("data-collapsed", String(!hovered));
  });

  it("clears a pending collapse timer on unmount", () => {
    vi.useFakeTimers();
    const view = renderNav();
    const aside = screen.getByRole("complementary");
    fireEvent.pointerEnter(aside, { pointerType: "mouse" });
    fireEvent.pointerLeave(aside, { pointerType: "mouse" });
    expect(vi.getTimerCount()).toBe(1);
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
