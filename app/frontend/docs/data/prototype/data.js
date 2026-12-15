import { createUi, listHash, parseHash, qcHash } from "./controller/state.js";
import { bindEvents } from "./controller/events.js";
import { renderDialog } from "./view/dialogs.js";
import { $, patch, patchKeyed } from "./view/dom.js";
import { renderDrawer } from "./view/drawer.js";
import { LEGEND, derivedRowHtml, emptyHtml, listHead, rowHtml } from "./view/list.js";
import { renderOverview, renderToolbar } from "./view/toolbar.js";
import { renderPanelBody, renderPanelFoot, renderQcMissing, renderQcTop } from "./view/qc.js";
import { renderViewer } from "./view/qc-viewer.js";
import { headerStatus, toastHtml } from "./view/shell.js";

// 数据页 (/data) 与质检工作区 (/data/:sessionId/qc) 的挂载与渲染. 渲染只读后端视图模型, 不推导业务状态.
export function mountData(backend, { initialRoute } = {}) {
  const ui = createUi();
  const el = {
    shell: $("#app-header-status"), page: $("#data"), main: $("#dp-main"), ov: $("#dp-ov"), tb: $("#dp-tb"),
    head: $("#dp-head"), rows: $("#dp-rows"), empty: $("#dp-empty"), legend: $("#dp-legend"), drawer: $("#dp-drawer"),
    qc: $("#qc"), qcTop: $("#qc-top"), qcViewer: $("#qc-viewer"), qcBody: $("#qc-body"), qcFoot: $("#qc-foot"),
    overlay: $("#dp-overlay"), toast: $("#dp-toast"), app: $(".app"),
  };
  let view = null;

  function applyHash() {
    const { route, params } = parseHash(location.hash);
    const prev = ui.route;
    ui.route = route;
    if (route.name === "list") ui.params = params;
    return prev;
  }

  function renderList() {
    view = backend.list(ui.params);
    const v = view;
    // 选择只保留当前可见且仍可选的行 (严格不预选, 也不保留看不见的勾选).
    const selectable = new Set(v.rows.filter((r) => r.selectable_for_batch).map((r) => r.session_id));
    for (const id of [...ui.selection]) if (!selectable.has(id)) ui.selection.delete(id);
    if (!v.rows.some((r) => r.session_id === ui.focusId)) ui.focusId = v.rows[0]?.session_id ?? null;

    patch(el.ov, renderOverview(v, ui));
    patch(el.tb, renderToolbar(v, ui));
    patch(el.head, v.rows.length ? listHead() : "");
    const items = [];
    for (const r of v.rows) {
      items.push({ key: r.session_id, html: rowHtml(r, ui) });
      for (const d of r.derived) items.push({ key: `${r.session_id}::${d.derived_id}`, html: derivedRowHtml(d, ui) });
    }
    patchKeyed(el.rows, items);
    const filtered = !!(ui.params.subfilter || ui.params.batch || ui.params.q || ui.params.location !== "all");
    patch(el.empty, v.rows.length ? "" : emptyHtml(v, ui, filtered));
    patch(el.legend, v.rows.length ? LEGEND : "");

    const d = ui.drawer ? backend.detail(ui.drawer.id) : null;
    el.drawer.hidden = !ui.drawer;
    el.page.classList.toggle("has-drawer", !!ui.drawer);
    if (ui.drawer) patch(el.drawer, renderDrawer(d, ui));
  }

  function renderQc() {
    view = backend.list({ tab: "all" }); // 外壳状态 (只读观看, 模拟模式) 与录制闸门
    const q = backend.qc(ui.route.id);
    const [top, viewer, body, foot] = q
      ? [renderQcTop(q), renderViewer(q, ui), renderPanelBody(q, ui), renderPanelFoot(q, ui)]
      : [...renderQcMissing(ui.route.id), "", ""];
    patch(el.qcTop, top);
    patch(el.qcViewer, viewer);
    patch(el.qcBody, body);
    patch(el.qcFoot, foot);
  }

  function render() {
    const isQc = ui.route.name === "qc";
    el.main.hidden = isQc;
    el.drawer.hidden = isQc || !ui.drawer;
    el.qc.hidden = !isQc;
    el.page.classList.toggle("is-qc", isQc);
    if (isQc) renderQc();
    else renderList();
    patch(el.shell, headerStatus(view));

    const dlg = renderDialog(ui.dialog, backend);
    const wasOpen = !!el.overlay.firstElementChild;
    patch(el.overlay, dlg);
    el.app.inert = !!dlg;
    document.documentElement.classList.toggle("is-modal-open", !!dlg);
    if (dlg && !wasOpen) ctl.focusDialog();
    patch(el.toast, toastHtml(ui.toast));
  }

  function navigate(hash, { replace = false } = {}) {
    if (location.hash === hash) return;
    if (replace) history.replaceState(null, "", hash);
    else history.pushState(null, "", hash);
    onRoute();
  }

  function onRoute() {
    const prev = applyHash();
    if (prev.name === "qc" && (ui.route.name !== "qc" || ui.route.id !== prev.id)) ctl.leaveQc(prev.id);
    if (ui.route.name === "qc" && (prev.name !== "qc" || prev.id !== ui.route.id)) ctl.enterQc(ui.route.id);
    ui.menu = null;
    render();
  }

  const ctl = bindEvents({ backend, ui, el, render, navigate, getView: () => view, listHash, qcHash });
  backend.subscribe(render);
  addEventListener("popstate", onRoute);
  addEventListener("hashchange", onRoute);

  if (initialRoute) {
    history.replaceState(null, "", listHash({ ...ui.params, ...initialRoute }));
  } else if (!location.hash.startsWith("#/data")) history.replaceState(null, "", "#/data");
  onRoute();
  // 详情抽屉中的计划有效期, 录制中时长等需要按秒刷新.
  setInterval(() => { if (ui.dialog?.step === "confirm" || view?.recording_gate?.active) render(); }, 1000);

  return {
    resetTransient() { ctl.resetTransient(); },
    applyRoute(route) { if (route) navigate(listHash({ ...ui.params, subfilter: null, ...route }), { replace: true }); },
  };
}
