// /data — overview, filters, recording list and the detail drawer (frontend design §3–§4).
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { dataApi, errText, exportUrl, type Action, type Detail, type ListParams, type Row } from "./api";
import { DataProvider, useData, useReadOnly } from "./context";
import { DialogHost, type DialogState } from "./Dialogs";
import { DrawerView, type DrawerOpen } from "./Drawer";
import { useListParams, useListView, useLive } from "./hooks";
import { DerivedRowView, EmptyState, Legend, ListHead, Overview, RecordingRow, Toolbar } from "./ListParts";
import type { ActionHandler } from "./ui";
import "./data.css";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * The detail drawer is a modal side sheet at every width (design §4): the page behind it (header, side nav, list) is
 * inert and greyed by the scrim, Tab cycles inside the drawer and the page does not scroll. The toast region stays live
 * so results of drawer actions are still announced.
 */
function useModalDrawer(drawer: React.RefObject<HTMLElement | null>, open: boolean) {
  useLayoutEffect(() => {
    const el = drawer.current;
    if (!open || !el) return;
    const inerted: HTMLElement[] = [];
    for (let node: HTMLElement | null = el; node && node.parentElement && node.parentElement !== document.body; node = node.parentElement) {
      for (const sib of node.parentElement.children) {
        if (sib === node || !(sib instanceof HTMLElement) || sib.inert || sib.querySelector(".toast-region") || sib.classList.contains("dp-scrim")) continue;
        sib.inert = true;
        inerted.push(sib);
      }
    }
    const root = document.documentElement;
    const overflow = root.style.overflow;
    root.style.overflow = "hidden";
    return () => {
      for (const sib of inerted) sib.inert = false;
      root.style.overflow = overflow;
    };
  }, [drawer, open]);
}

function trapTab(ev: React.KeyboardEvent<HTMLElement>) {
  if (ev.key !== "Tab") return;
  const items = [...ev.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((x) => x.getClientRects().length || x === document.activeElement);
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (ev.shiftKey && (document.activeElement === first || !ev.currentTarget.contains(document.activeElement))) {
    ev.preventDefault();
    last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault();
    first.focus();
  }
}

export const qcPath = (id: string) => `/data/${encodeURIComponent(id)}/qc`;

/** One dispatcher for row buttons, "more" menus, drawer actions and the QC workspace's next steps. */
export function useActionHandler({ openDrawer, setDialog, lastOperator }: {
  openDrawer: (id: string, open?: DrawerOpen) => void;
  setDialog: (d: DialogState) => void;
  lastOperator: () => string;
}) {
  const { run, toast } = useData();
  const navigate = useNavigate();
  return useCallback((sessionId: string, legacy: boolean): ActionHandler => (a: Action, extra) => {
    if (!a.enabled) {
      toast(`${a.disabled_reason ?? "当前不可用"}${a.diagnostic_target ? ". 可点击概览条的\"查看诊断\"" : ""}`, "warn");
      return;
    }
    switch (a.id) {
      case "transfer":
      case "resume_transfer":
        void run(`transfer-${sessionId}`, () => dataApi.createJob("transfer", [sessionId]), {
          onOk: () => toast("已提交回传", "ok"),
          onError: (e) => toast(errText(e), "warn"),
        });
        return;
      case "cancel_transfer":
      case "cancel_job":
        void run(`cancel-${sessionId}`, () => dataApi.cancelRecordingJob(sessionId), {
          onOk: () => toast(a.id === "cancel_transfer" ? "已取消回传 · 已传部分保留在本机暂存, 可点击\"继续\"续传" : "已取消", "info"),
        });
        return;
      case "qc": navigate(qcPath(sessionId)); return;
      case "view_warnings": openDrawer(sessionId, { section: "replay", tl: "qc" }); return;
      case "forensic": openDrawer(sessionId, { section: "forensic" }); return;
      case "detail": openDrawer(sessionId); return;
      case "derived_detail": openDrawer(sessionId, { section: "derived" }); return;
      case "supplement": openDrawer(sessionId, { section: "sheet", sheet: true }); return;
      case "archive": setDialog({ type: "archive", id: sessionId, legacy, operator: lastOperator() }); return;
      case "smooth": setDialog({ type: "smooth", id: sessionId }); return;
      case "redo":
        void run(`redo-${sessionId}`, () => dataApi.redo(sessionId), {
          onOk: (r) => toast(`${r.already ? "已登记过重采需求" : "已安排重采"}，批次「${r.batch}」待重采 ${r.redo} 段${r.batch_closed ? "。原批次已关闭，请新建批次补采" : "，采集页批次条同步显示"}`, "ok"),
          onError: (e) => toast(errText(e), "warn"),
        });
        return;
      case "cleanup": setDialog({ type: "cleanup", targets: [sessionId], derived: [] }); return;
      case "cleanup_cache": setDialog({ type: "cleanup", targets: [sessionId], derived: [], scope: "cache" }); return;
      case "cleanup_incoming": setDialog({ type: "cleanup", targets: [sessionId], derived: [], scope: "local" }); return;
      case "cleanup_processed":
        if (extra?.derived) setDialog({ type: "cleanup", targets: [sessionId], derived: [extra.derived], scope: "processed" });
        return;
      default:
    }
  }, [navigate, openDrawer, run, setDialog, toast, lastOperator]);
}

function DataList() {
  const { params, drawerId, update } = useListParams();
  const { data: v, error, reload } = useListView(params);
  const { run, toast, busy, bump } = useData();
  const readOnly = useReadOnly();
  const navigate = useNavigate();
  const [selection, setSelection] = useState<ReadonlySet<string>>(new Set());
  const [focusId, setFocusId] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState<DrawerOpen>({});
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const headRef = useRef<HTMLDivElement | null>(null);
  const rowsRef = useRef<HTMLDivElement | null>(null);
  const drawerRef = useRef<HTMLDivElement | null>(null);

  const detail = useLive<Detail>(drawerId ? () => dataApi.detail(drawerId) : null, [drawerId]);
  const drawerData = detail.data && detail.data.session_id === drawerId ? detail.data : null;
  const rows = useMemo(() => v?.rows ?? [], [v]);

  // Selection only keeps rows that are visible and still selectable (never preselected).
  useEffect(() => {
    const ok = new Set(rows.filter((r) => r.selectable_for_batch).map((r) => r.session_id));
    setSelection((prev) => {
      const next = new Set([...prev].filter((id) => ok.has(id)));
      return next.size === prev.size ? prev : next;
    });
    if (!rows.some((r) => r.session_id === focusId)) setFocusId(rows[0]?.session_id ?? null);
  }, [rows, focusId]);

  const openDrawer = useCallback((id: string, open: DrawerOpen = {}) => {
    setDrawerOpen(open);
    setFocusId(id);
    update({ id });
  }, [update]);
  // Closing returns focus to the drawer's row once the drawer is gone and the list is no longer inert.
  const restoreRow = useRef<string | null>(null);
  const closeDrawer = useCallback(() => {
    restoreRow.current = drawerId;
    update({ id: null });
  }, [drawerId, update]);

  const handlerFor = useActionHandler({ openDrawer, setDialog, lastOperator: () => v?.last_operator ?? "" });
  const cancelFor = (id: string) => () => void run(`cancel-${id}`, () => dataApi.cancelRecordingJob(id), { onOk: () => toast("已取消", "info") });

  // Header follows the rows' horizontal scroll and pads for the rows' vertical scrollbar.
  const syncTable = useCallback(() => {
    const head = headRef.current;
    const body = rowsRef.current;
    if (!head || !body) return;
    head.style.setProperty("--dp-sbw", `${body.offsetWidth - body.clientWidth}px`);
    head.scrollLeft = body.scrollLeft;
  }, []);
  useLayoutEffect(syncTable);
  useEffect(() => {
    const body = rowsRef.current;
    if (!body || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(syncTable);
    ro.observe(body);
    return () => ro.disconnect();
  }, [syncTable, v === null]);

  // Esc closes the drawer; "/" focuses search.
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (dialog || ev.defaultPrevented) return;
      const t = ev.target;
      const typing = t instanceof Element && t.closest("input, textarea, select, [contenteditable]");
      if (ev.key === "Escape" && drawerId) {
        ev.preventDefault();
        closeDrawer();
      } else if (ev.key === "/" && !typing) {
        ev.preventDefault();
        searchRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [dialog, drawerId, closeDrawer]);

  useModalDrawer(drawerRef, !!drawerId);
  useEffect(() => {
    const id = restoreRow.current;
    if (drawerId || !id) return;
    restoreRow.current = null;
    (document.querySelector(`[data-row="${CSS.escape(id)}"]`) as HTMLElement | null)?.focus({ preventScroll: true });
  }, [drawerId]);

  const onRowKey = (r: Row) => (ev: React.KeyboardEvent<HTMLDivElement>) => {
    if (ev.target !== ev.currentTarget) return;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      const i = rows.findIndex((x) => x.session_id === r.session_id);
      const next = rows[Math.min(rows.length - 1, Math.max(0, i + (ev.key === "ArrowDown" ? 1 : -1)))];
      if (!next) return;
      setFocusId(next.session_id);
      if (drawerId) update({ id: next.session_id });
      requestAnimationFrame(() => {
        const el = document.querySelector(`[data-row="${CSS.escape(next.session_id)}"]`) as HTMLElement | null;
        el?.focus({ preventScroll: true });
        el?.scrollIntoView?.({ block: "nearest" });
      });
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      openDrawer(r.session_id);
    }
  };

  const setParams = (patch: Partial<ListParams>) => update(patch);
  const selected = rows.map((r) => r.session_id).filter((id) => selection.has(id));
  const filtered = !!(params.subfilter || params.batch || params.q || params.location !== "all");

  const refresh = async () => {
    setRefreshing(true);
    const res = await dataApi.list(params, true);
    setRefreshing(false);
    if (res.ok) {
      bump();
      toast(res.data.robot_online ? "已刷新: 本机目录已重新扫描, 板端清单已重新读取" : "已刷新本机目录; 板端未连接, 板端行显示上次缓存", "info");
    } else toast(errText(res.error), "error");
  };
  const exportCsv = () => {
    const a = document.createElement("a");
    a.href = exportUrl(params);
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast(`已导出 ${rows.length} 条记录单 (CSV, UTF-8 带 BOM)`, "ok");
  };
  const bulkTransfer = () => void run("bulk-transfer", () => dataApi.createJob("transfer", selected, { batch: true }), {
    onOk: (r) => {
      setSelection(new Set());
      toast(`已提交 ${r.accepted} 段回传, 逐段执行${r.skipped.length ? `; ${r.skipped.length} 段不满足条件已跳过, 完成后在汇总中列出原因` : ""}`, "ok");
    },
    onError: (e) => toast(`${errText(e)}${(e.skipped?.length ?? 0) > 1 ? ` (共 ${e.skipped?.length} 段均不满足条件)` : ""}`, "warn"),
  });

  return (
    <main className="dp rp-data" aria-label="数据">
      <div className="dp-main">
        <Overview v={v} params={params}
          onSub={(k) => setParams({ tab: "pending", subfilter: params.tab === "pending" && params.subfilter === k ? null : k })}
          onDiag={() => navigate("/settings")}
          onGate={() => navigate("/capture")} />
        <Toolbar v={v} params={params} selected={selected.length} refreshing={refreshing} busyBulk={busy("bulk-transfer")} searchRef={searchRef}
          onParams={setParams} onRefresh={() => void refresh()} onExport={exportCsv}
          onSelectTransferable={() => {
            const ok = rows.filter((r) => r.next_action?.id === "transfer" && r.next_action.enabled && r.selectable_for_batch);
            if (!ok.length) toast("当前列表没有允许回传的待回传录制", "info");
            setSelection(new Set([...selection, ...ok.map((r) => r.session_id)]));
          }}
          onBulkTransfer={bulkTransfer}
          onBulkCleanup={() => setDialog({ type: "cleanup", targets: selected, derived: [] })}
          onSelectNone={() => setSelection(new Set())}
          onNoticeRetry={(n) => void run("retry", () => dataApi.retryNotice(n.id), { onOk: (r) => toast(`已重新提交 ${r.accepted} 段回传`, "ok"), onError: (e) => toast(errText(e), "warn") })}
          onNoticeDismiss={(n) => void run(`dismiss-${n.id}`, () => dataApi.dismissNotice(n.id))}
          onOpen={(id) => openDrawer(id)} />
        <section className="dp-list" aria-labelledby="dp-list-title" aria-busy={!v && !error}>
          <header className="dp-list__head card__head">
            <h2 className="card__title" id="dp-list-title">已录制数据</h2>
            <span className="help">按开始时间倒序 · 点击行查看详情</span>
          </header>
          <div className="dp-table-grid" role="table" aria-label="已录制数据">
            <div role="rowgroup" className="dp-thead" ref={headRef}>{rows.length > 0 && <ListHead />}</div>
            <div role="rowgroup" className="dp-tbody" ref={rowsRef} onScroll={syncTable}>
              {rows.map((r) => (
                <React.Fragment key={r.session_id}>
                  <div className="dp-rw">
                    <RecordingRow r={r} selected={selection.has(r.session_id)} active={drawerId === r.session_id} focus={focusId === r.session_id}
                      onSelect={(checked) => setSelection((prev) => {
                        const next = new Set(prev);
                        if (checked) next.add(r.session_id);
                        else next.delete(r.session_id);
                        return next;
                      })}
                      onOpen={() => openDrawer(r.session_id)}
                      onAction={handlerFor(r.session_id, r.legacy_schema)}
                      onCancel={cancelFor(r.session_id)}
                      onKeyNav={onRowKey(r)} />
                  </div>
                  {r.derived.map((d) => (
                    <div className="dp-rw" key={d.derived_id}>
                      <DerivedRowView d={d} onAction={handlerFor(r.session_id, r.legacy_schema)} onOpen={() => openDrawer(r.session_id, { section: "derived" })}
                        onCancel={cancelFor(r.session_id)} />
                    </div>
                  ))}
                </React.Fragment>
              ))}
            </div>
          </div>
          {/* Until the first list arrives only this card waits; the overview and toolbar above are already usable. */}
          {!v && (
            <div className="dp-empty" role={error ? "alert" : "status"}>
              {error ? (
                <>
                  <h3>数据列表加载失败</h3>
                  <p className="help">{errText(error)}</p>
                  <button type="button" className="btn btn--secondary" onClick={() => void reload()}>重试</button>
                </>
              ) : <p className="help"><span className="spin" aria-hidden="true" /> 正在读取录制库…</p>}
            </div>
          )}
          {v && !rows.length && (
            <EmptyState params={params} filtered={filtered} onAll={() => setParams({ tab: "all", subfilter: null })}
              onClear={() => setParams({ subfilter: null, batch: "", q: "", location: "all" })} />
          )}
          {rows.length > 0 && <Legend />}
        </section>
        {readOnly && <p className="help dp-ro-note" role="note">只读观看: 回传, 质检, 归档与清理需先在顶部栏点击"接管操作".</p>}
      </div>
      {drawerId && <div className="dp-scrim" aria-hidden="true" onClick={closeDrawer} />}
      {drawerId && (
        <div className="dp-drawer" ref={drawerRef} role="dialog" aria-modal="true" aria-labelledby="dp-dr-title" onKeyDown={trapTab}>
          <DrawerView d={drawerData} missing={detail.error?.code === "NOT_FOUND"} open={drawerOpen} onClose={closeDrawer}
            onAction={drawerData ? handlerFor(drawerData.session_id, drawerData.legacy_schema) : () => undefined}
            onCancelJob={cancelFor(drawerId)} onSaved={() => void detail.reload()} />
        </div>
      )}
      <DialogHost dialog={dialog} onClose={() => setDialog(null)} />
    </main>
  );
}

export function DataPage(): React.ReactElement {
  return (
    <DataProvider>
      <DataList />
    </DataProvider>
  );
}
