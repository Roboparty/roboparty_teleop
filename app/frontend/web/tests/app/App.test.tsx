import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "@src/app/App";
import { useAppStore } from "@src/shared/store/appStore";
import { makeBaseSnapshot } from "@tests/support/fixtures";
import { setupAppStore } from "@tests/support/store";

const originalTitle = document.title;
setupAppStore();

function LocationProbe() {
  const { pathname, search, hash, key } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="location" data-location-key={key}>{pathname}{search}{hash}</output>
      <button onClick={() => navigate(-1)}>back</button>
      <button onClick={() => navigate(1)}>forward</button>
    </>
  );
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
      <LocationProbe />
    </MemoryRouter>,
  );
}

const location = () => screen.getByTestId("location").textContent;

/** Observe modified clicks, then suppress browser navigation that jsdom cannot perform. */
function clickPrevented(el: Element, init: MouseEventInit): boolean {
  let prevented = false;
  const observe = (ev: Event) => {
    prevented = ev.defaultPrevented;
    ev.preventDefault();
  };
  document.addEventListener("click", observe);
  try {
    fireEvent.click(el, init);
    return prevented;
  } finally {
    document.removeEventListener("click", observe);
  }
}

afterEach(() => {
  document.title = originalTitle;
});

describe("app sections", () => {
  it.each([
    ["/tasks", "任务"], ["/tasks/t1", "任务"], ["/capture", "采集"], ["/data", "数据"], ["/settings", "设置"],
  ])("resolves %s to the %s section for title and nav", (path, label) => {
    renderAt(path);
    expect(document.title).toBe(`${label} · RoboParty 数采平台`);
    const nav = screen.getByRole("navigation", { name: "主导航" });
    expect(nav.querySelector('[aria-current="page"]')).toHaveTextContent(label);
  });

  it.each(["/", "/nowhere", "/data-extra", "/settings-extra", "/data/child", "/settings/child"])(
    "redirects %s to home (the task page by default)", (path) => {
      renderAt(path);
      expect(location()).toBe("/tasks");
      expect(document.title).toBe("任务 · RoboParty 数采平台");
      expect(screen.getByRole("link", { name: "任务" })).toHaveAttribute("aria-current", "page");
    },
  );

  it("routes the root to capture during a batch while the brand always goes to tasks", () => {
    const snap = makeBaseSnapshot();
    useAppStore.setState({ snapshot: { ...snap, tasks: { ...snap.tasks, home: "capture" } } });
    renderAt("/");
    expect(location()).toBe("/capture");
    const brand = screen.getByRole("link", { name: "RoboParty, 返回任务" });
    expect(brand).toHaveAttribute("href", "/tasks");
    fireEvent.click(brand);
    expect(location()).toBe("/tasks");
  });

  it("waits for the first snapshot before choosing home", () => {
    useAppStore.setState({ snapshot: null });
    renderAt("/");
    expect(location()).toBe("/");
    expect(screen.getByRole("main", { name: "正在连接" })).toHaveTextContent("正在连接后端…");
    act(() => useAppStore.setState({ snapshot: makeBaseSnapshot() }));
    expect(location()).toBe("/tasks");
  });

  it("lists the sections in task → capture → data → settings order", () => {
    renderAt("/data");
    const links = screen.getByRole("navigation", { name: "主导航" }).querySelectorAll("a");
    expect(Array.from(links, (a) => a.textContent)).toEqual(["任务", "采集", "数据", "设置"]);
  });

  it("keeps aria-current off the brand link", () => {
    renderAt("/tasks");
    expect(screen.getByRole("link", { name: "RoboParty, 返回任务" })).not.toHaveAttribute("aria-current");
  });

  describe.each(["", "?session=one#details"])("same-section navigation with suffix %s", (suffix) => {
    it.each([
      ["/data", "数据"], ["/capture", "采集"], ["/tasks", "RoboParty, 返回任务"],
    ])("preserves the location and history entry when clicking %s via %s", (path, name) => {
      renderAt(path + suffix);
      const key = screen.getByTestId("location").getAttribute("data-location-key");
      fireEvent.click(screen.getByRole("link", { name }));
      expect(location()).toBe(path + suffix);
      expect(screen.getByTestId("location")).toHaveAttribute("data-location-key", key);
    });
  });

  it.each([{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }])(
    "allows browser handling for modified clicks %j", (init) => {
      renderAt("/capture?session=one#details");
      for (const name of ["采集", "RoboParty, 返回任务"]) {
        expect(clickPrevented(screen.getByRole("link", { name }), init)).toBe(false);
      }
      expect(location()).toBe("/capture?session=one#details");
    },
  );

  it("navigates from the brand and nav items to other sections", () => {
    renderAt("/settings");
    fireEvent.click(screen.getByRole("link", { name: "数据" }));
    expect(location()).toBe("/data");
    fireEvent.click(screen.getByRole("link", { name: "RoboParty, 返回任务" }));
    expect(location()).toBe("/tasks");
  });

  it("updates the title and selected link when navigating back and forward", () => {
    renderAt("/data");
    fireEvent.click(screen.getByRole("link", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "back" }));
    expect(location()).toBe("/data");
    expect(document.title).toBe("数据 · RoboParty 数采平台");
    expect(screen.getByRole("link", { name: "数据" })).toHaveAttribute("aria-current", "page");
    fireEvent.click(screen.getByRole("button", { name: "forward" }));
    expect(location()).toBe("/settings");
    expect(document.title).toBe("设置 · RoboParty 数采平台");
    expect(screen.getByRole("link", { name: "设置" })).toHaveAttribute("aria-current", "page");
  });

  it("keeps the connection across route changes and disconnects on unmount", () => {
    const disconnect = vi.fn();
    const connect = vi.fn(() => disconnect);
    useAppStore.setState({ connect });
    const view = renderAt("/data");
    fireEvent.click(screen.getByRole("link", { name: "设置" }));
    expect(connect).toHaveBeenCalledTimes(1);
    expect(disconnect).not.toHaveBeenCalled();
    view.unmount();
    expect(disconnect).toHaveBeenCalledTimes(1);
  });
});
