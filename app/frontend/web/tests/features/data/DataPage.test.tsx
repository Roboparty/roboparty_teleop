import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { describe, expect, it, vi, type Mock } from "vitest";
import { DataPage } from "@src/features/data/DataPage";
import { QcPage } from "@src/features/data/QcPage";
import { setupAppStore } from "@tests/support/store";
import fixtures from "./fixtures.json";

setupAppStore();

type Reply = { status?: number; body: unknown };
type Handler = (url: string, init: RequestInit) => Reply | undefined;

function mockFetch(handler: Handler = () => undefined): Mock {
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    const custom = handler(url, init);
    const route = custom ?? defaults(url, init);
    return new Response(JSON.stringify(route.body), { status: route.status ?? 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

function defaults(url: string, init: RequestInit): Reply {
  const method = init.method ?? "GET";
  if (url.includes("/recordings?")) return { body: fixtures.list };
  if (url.endsWith("/qc") && method === "GET") return { body: fixtures.qc };
  if (url.includes("/cleanup/scopes")) return { body: fixtures.scopes };
  if (url.includes("/cleanup/plans") && !url.includes("execute")) return { body: fixtures.plan };
  if (/\/recordings\/[^/]+$/.test(url) && method === "GET") return { body: fixtures.detail };
  return { body: { ok: true, skipped: [] } };
}

const calls = (fetchMock: Mock, part: string) =>
  fetchMock.mock.calls.filter(([u]) => String(u).includes(part)).map(([u, init]) => ({ url: String(u), init: init as RequestInit }));

function Where() {
  const loc = useLocation();
  return <span data-testid="where">{loc.pathname + loc.search}</span>;
}

function TestNavigation() {
  const navigate = useNavigate();
  return <>
    <button onClick={() => navigate("/data/other/qc")}>打开另一段</button>
    <button onClick={() => navigate(`/data/${fixtures.qc.session_id}/qc`)}>重新打开原段</button>
  </>;
}

function renderAt(path = "/data?tab=all", navigation = false) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/data" element={<DataPage />} />
        <Route path="/data/:sessionId/qc" element={<QcPage />} />
      </Routes>
      <Where />
      {navigation && <TestNavigation />}
    </MemoryRouter>,
  );
}

const row = (suffix: string) => document.querySelector(`[data-row$="_${suffix}"]`) as HTMLElement;

describe("DataPage", () => {
  it("renders backend rows, overview counts and per-row next steps without deriving state", async () => {
    mockFetch();
    renderAt();
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /待回传\s*6/ })).toBeInTheDocument();
    expect(within(row("a02c")).getByRole("button", { name: "回传" })).toBeInTheDocument();
    expect(within(row("77c2a")).getByRole("button", { name: "查看原因与取证指引" })).toBeInTheDocument();
    expect(within(row("77c2a")).getAllByText("未正常收尾").length).toBeGreaterThan(0);
    // The smoothed source shows its derived child row.
    expect(screen.getByText("上半身平滑 60ms")).toBeInTheDocument();
  });

  it("renders the overview and toolbar at once and waits for the list only inside the list card", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = String(input);
      if (url.includes("/recordings?")) await gate;
      const route = defaults(url, init);
      return new Response(JSON.stringify(route.body), { status: route.status ?? 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fn);
    renderAt();
    expect(await screen.findByRole("heading", { name: "待办" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /待回传\s*读取中/ })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /待处理/ })).toBeInTheDocument();
    expect(screen.getByRole("searchbox")).toBeInTheDocument();
    const list = screen.getByRole("region", { name: "已录制数据" });
    expect(list).toHaveAttribute("aria-busy", "true");
    expect(within(list).getByText(/正在读取录制库/)).toBeInTheDocument();

    // Filters work before the list arrives.
    fireEvent.click(screen.getByRole("tab", { name: /异常/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/data?tab=abnormal"));

    await act(async () => release());
    await waitFor(() => expect(row("77c2a")).toBeInTheDocument());
    expect(list).toHaveAttribute("aria-busy", "false");
    expect(screen.queryByText(/正在读取录制库/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /待回传\s*6/ })).toBeInTheDocument();
  });

  it("submits a transfer job for the row's primary button", async () => {
    const fetchMock = mockFetch();
    renderAt();
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    fireEvent.click(within(row("a02c")).getByRole("button", { name: "回传" }));
    await waitFor(() => expect(calls(fetchMock, "/api/v1/jobs")).toHaveLength(1));
    const body = JSON.parse(String(calls(fetchMock, "/api/v1/jobs")[0].init.body));
    expect(body).toMatchObject({ kind: "transfer", targets: [fixtures.list.rows[0].session_id] });
    expect(await screen.findByText("已提交回传")).toBeInTheDocument();
  });

  it("explains a disabled action instead of running it", async () => {
    const fetchMock = mockFetch();
    renderAt();
    await waitFor(() => expect(row("77c2a")).toBeInTheDocument());
    fireEvent.click(within(row("77c2a")).getByRole("button", { name: "更多操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /清理/ }));
    expect(await screen.findByText(/录制未正常收尾, 系统不删除未收尾数据/, { selector: ".toast span" })).toBeInTheDocument();
    expect(calls(fetchMock, "/cleanup")).toHaveLength(0);
  });

  it("filters through the URL and the backend query", async () => {
    const fetchMock = mockFetch();
    renderAt("/data");
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /待质检/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toContain("sub=qc"));
    await waitFor(() => expect(calls(fetchMock, "subfilter=qc").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("tab", { name: /异常/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/data?tab=abnormal"));
  });

  it("opens the detail drawer from a row and closes it with Escape", async () => {
    mockFetch();
    renderAt();
    await waitFor(() => expect(row("c03")).toBeInTheDocument());
    fireEvent.click(row("c03"));
    expect(await screen.findByRole("heading", { name: fixtures.detail.session_id })).toBeInTheDocument();
    expect(screen.getByText("生命周期时间线")).toBeInTheDocument();
    expect(screen.getByTestId("where").textContent).toContain(`id=${fixtures.detail.session_id}`);
    expect(document.querySelectorAll("#dp-sec-derived tbody tr")).toHaveLength(16);
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).not.toContain("id="));
  });

  it("opens the drawer as a modal sheet: background inert, focus on close, scrim click closes", async () => {
    mockFetch();
    renderAt();
    await waitFor(() => expect(row("c03")).toBeInTheDocument());
    fireEvent.click(row("c03"));
    const drawer = await screen.findByRole("dialog", { name: fixtures.detail.session_id });
    expect(drawer).toHaveAttribute("aria-modal", "true");
    await waitFor(() => expect(document.activeElement).toBe(within(drawer).getByRole("button", { name: "收起详情" })));
    expect((document.querySelector(".dp-main") as HTMLElement).inert).toBe(true);
    expect((document.querySelector(".toast-region")?.parentElement as HTMLElement).inert).toBeFalsy();
    fireEvent.click(document.querySelector(".dp-scrim") as HTMLElement);
    await waitFor(() => expect(screen.getByTestId("where").textContent).not.toContain("id="));
    expect((document.querySelector(".dp-main") as HTMLElement).inert).toBe(false);
  });

  it("filters by batch through the pop-up menu and moves the location control with arrow keys", async () => {
    const fetchMock = mockFetch();
    renderAt();
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    const trigger = screen.getByRole("button", { name: /批次\s*全部批次/ });
    fireEvent.click(trigger);
    const menu = screen.getByRole("menu", { name: "批次筛选" });
    expect(document.activeElement).toBe(within(menu).getByRole("menuitemradio", { name: /全部批次/ }));
    expect(within(menu).getByRole("menuitemradio", { name: /全部批次/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: /1216 上午场/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toContain("batch=b_am"));
    await waitFor(() => expect(calls(fetchMock, "batch=b_am").length).toBeGreaterThan(0));
    expect(screen.queryByRole("menu", { name: "批次筛选" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /批次\s*1216 上午场/ })).toBeInTheDocument();

    const all = screen.getByRole("radio", { name: "全部" });
    fireEvent.keyDown(all, { key: "ArrowRight" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toContain("loc=local"));
  });

  it("shows counts as fixed-width badges capped at 99+ and no separate cleanup-suggestion button", async () => {
    const list = { ...fixtures.list, tab_counts: { ...fixtures.list.tab_counts, all: 128 },
      storage: { ...fixtures.list.storage, local: { ...fixtures.list.storage.local, low: true } } };
    mockFetch((url) => (url.includes("/recordings?") ? { body: list } : undefined));
    renderAt();
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    const allTab = screen.getByRole("tab", { name: /全部/ });
    expect(allTab.querySelector(".dp-num")?.textContent).toBe("99+128");
    expect(allTab.querySelector(".dp-num")).toHaveAttribute("title", "128");
    const cleanup = screen.getByRole("button", { name: /可清理/ });
    expect(cleanup).toHaveClass("sb-pill", "is-warn");
    expect(screen.queryByRole("button", { name: /清理建议/ })).not.toBeInTheDocument();
  });

  it("validates the archive dialog locally, then posts the archive mark", async () => {
    const fetchMock = mockFetch();
    renderAt(`/data?tab=all&id=${fixtures.detail.session_id}`);
    const drawer = await screen.findByRole("dialog", { name: fixtures.detail.session_id });
    fireEvent.click(await within(drawer).findByRole("button", { name: "标记已归档" }));
    const dialog = await screen.findByRole("dialog", { name: "标记已归档" });
    fireEvent.click(within(dialog).getByRole("button", { name: "确认标记已归档" }));
    expect(within(dialog).getByText("请先勾选确认已留存到团队存储")).toBeInTheDocument();
    expect(calls(fetchMock, "/archive")).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(within(dialog).getByPlaceholderText("填写姓名"), { target: { value: "赵质检" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "确认标记已归档" }));
    await waitFor(() => expect(calls(fetchMock, "/archive")).toHaveLength(1));
    expect(JSON.parse(String(calls(fetchMock, "/archive")[0].init.body))).toEqual({ confirmed: true, operator: "赵质检", location: "" });
  });

  it("keeps the cleanup delete button disabled until every risk is acknowledged and 删除 is typed", async () => {
    const fetchMock = mockFetch((url) => (url.includes("/execute") ? { body: { ok: true, job_id: "job_1", skipped: [] } } : undefined));
    renderAt();
    await waitFor(() => expect(row("a02c")).toBeInTheDocument());
    fireEvent.click(within(row("a02c")).getByRole("button", { name: "更多操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /清理/ }));
    const scopeDialog = await screen.findByRole("dialog", { name: "清理 · 选择范围" });
    await waitFor(() => expect(within(scopeDialog).getAllByRole("radio").length).toBe(3));
    fireEvent.click(within(scopeDialog).getByRole("radio", { name: /删除板端副本/ }));
    fireEvent.click(within(scopeDialog).getByRole("button", { name: "生成清理计划" }));
    const confirm = await screen.findByRole("alertdialog");
    const del = within(confirm).getByRole("button", { name: /^删除 1 段/ });
    expect(del).toBeDisabled();
    for (const box of within(confirm).getAllByRole("checkbox")) fireEvent.click(box);
    expect(del).toBeDisabled();
    fireEvent.change(within(confirm).getByPlaceholderText("删除"), { target: { value: "删除" } });
    expect(del).toBeEnabled();
    fireEvent.click(del);
    await waitFor(() => expect(calls(fetchMock, "/execute")).toHaveLength(1));
    expect(JSON.parse(String(calls(fetchMock, "/execute")[0].init.body))).toEqual({
      ack_risks: ["NO_LOCAL_COPY", "NOT_ARCHIVED", "NOT_INSPECTED"], confirm_text: "删除",
    });
  });
});

describe("QcPage", () => {
  it("blocks 合格 until every report warning is acknowledged, and releases the viewer on leave", async () => {
    const fetchMock = mockFetch();
    const view = renderAt(`/data/${fixtures.qc.session_id}/qc`);
    expect(await screen.findByText("L1 完整性")).toBeInTheDocument();
    expect(screen.getByText(/右手命令/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /^合格/ }));
    fireEvent.change(screen.getByPlaceholderText("填写姓名"), { target: { value: "赵质检" } });
    fireEvent.click(screen.getByRole("button", { name: "保存质检结论" }));
    expect(await screen.findByText(/存在未逐条确认/)).toBeInTheDocument();
    expect(calls(fetchMock, "/qc").filter((c) => c.init.method === "PUT")).toHaveLength(0);

    fireEvent.click(screen.getByRole("checkbox", { name: "已确认无影响" }));
    await waitFor(() => expect(calls(fetchMock, `/qc/warnings/${fixtures.qc.l1.warnings[0].key}`)).toHaveLength(1));

    await act(async () => view.unmount());
    expect(calls(fetchMock, "/replay").some((c) => c.init.method === "DELETE")).toBe(true);
  });

  it("requires a time range and reason for 有条件可用", async () => {
    const fetchMock = mockFetch();
    renderAt(`/data/${fixtures.qc.session_id}/qc`);
    expect(await screen.findByText("L1 完整性")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /有条件可用/ }));
    fireEvent.change(screen.getByPlaceholderText("填写姓名"), { target: { value: "赵质检" } });
    fireEvent.click(screen.getByRole("button", { name: "保存质检结论" }));
    expect(await screen.findByText(/必须填写问题时间段/)).toBeInTheDocument();
    expect(screen.getByText("选择有条件可用时必须填写原因")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText(/00:12-00:18/), { target: { value: "00:12-00:18" } });
    fireEvent.change(screen.getByPlaceholderText(/必填/), { target: { value: "右手短时卡顿" } });
    fireEvent.click(screen.getByRole("button", { name: "保存质检结论" }));
    await waitFor(() => expect(calls(fetchMock, "/qc").filter((c) => c.init.method === "PUT")).toHaveLength(1));
  });
});


describe("data production regressions", () => {
  it.each(["b_am", "1216 上午场"])("resolves batch URL %s in the menu and export", async (batch) => {
    const fetchMock = mockFetch();
    renderAt(`/data?tab=all&batch=${encodeURIComponent(batch)}`);
    const trigger = await screen.findByRole("button", { name: /批次\s*1216 上午场/ });
    fireEvent.click(trigger);
    const selected = within(screen.getByRole("menu", { name: "批次筛选" })).getByRole("menuitemradio", { name: /1216 上午场/ });
    expect(selected).toHaveAttribute("aria-checked", "true");
    expect(document.activeElement).toBe(selected);
    expect(new URL(calls(fetchMock, "/recordings?")[0].url, "http://localhost").searchParams.get("batch")).toBe(batch);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("button", { name: /导出/ }));
    const anchor = click.mock.instances[0] as HTMLAnchorElement;
    expect(new URL(anchor.href).searchParams.get("batch")).toBe(batch);
  });

  function delayedSave() {
    let release!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => { release = resolve; });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = String(input);
      if (url.endsWith("/qc") && init.method === "PUT") return pending;
      const reply = defaults(url, init);
      const body = url.endsWith("/qc") && (init.method ?? "GET") === "GET"
        ? { ...fixtures.qc, session_id: decodeURIComponent(url.split("/").at(-2)!) } : reply.body;
      return new Response(JSON.stringify(body), { status: reply.status ?? 200, headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);
    return { fetchMock, release };
  }

  async function submit() {
    await screen.findByText("L1 完整性");
    fireEvent.click(screen.getByRole("radio", { name: /不合格/ }));
    fireEvent.change(screen.getByPlaceholderText("填写姓名"), { target: { value: "赵质检" } });
    fireEvent.change(screen.getByPlaceholderText(/必填/), { target: { value: "动作不完整" } });
    fireEvent.click(screen.getByRole("button", { name: "保存质检结论" }));
  }

  it("uses the submitted conclusion when the form changes during save", async () => {
    const { fetchMock, release } = delayedSave();
    renderAt(`/data/${fixtures.qc.session_id}/qc`);
    await submit();
    fireEvent.click(screen.getByRole("radio", { name: /有条件可用/ }));
    await act(async () => release(new Response(JSON.stringify({ ok: true, revision: 7 }))));
    expect(await screen.findByText("已保存第 7 次质检记录 · 不合格")).toBeInTheDocument();
    const request = calls(fetchMock, "/qc").find((c) => c.init.method === "PUT")!;
    expect(JSON.parse(String(request.init.body)).conclusion).toBe("rejected");
  });

  it.each([
    ["list", "success"], ["list", "error"],
    ["other", "success"], ["other", "error"],
    ["reopen", "success"], ["reopen", "error"],
  ])("ignores stale save after navigation to %s (%s)", async (destination, result) => {
    const { fetchMock, release } = delayedSave();
    renderAt(`/data/${fixtures.qc.session_id}/qc`, true);
    await submit();
    if (destination === "list") {
      fireEvent.click(screen.getByRole("button", { name: "返回数据列表" }));
      await screen.findByRole("searchbox");
    } else {
      fireEvent.click(screen.getByRole("button", { name: "打开另一段" }));
      await screen.findByText("L1 完整性");
      if (destination === "reopen") {
        fireEvent.click(screen.getByRole("button", { name: "重新打开原段" }));
        await screen.findByText("L1 完整性");
      }
    }
    const body = result === "success" ? { ok: true, revision: 7 }
      : { code: "VALIDATION", object: "qc", problem: "old error", next_step: "retry", fields: { reason: "过期保存错误" } };
    await act(async () => release(new Response(JSON.stringify(body), { status: result === "success" ? 200 : 400 })));
    expect(screen.queryByText(/已保存.*7/)).not.toBeInTheDocument();
    expect(screen.queryByText("过期保存错误")).not.toBeInTheDocument();
    expect(calls(fetchMock, "/replay").some((c) => c.init.method === "DELETE")).toBe(true);
  });
});
