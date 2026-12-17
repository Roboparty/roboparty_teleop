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
    head: $("#dp-head"), rows: $("#dp-rows"), empty: $("#dp-empty"), legend: $("#dp-legend"), drawer: $("#dp-drawer"), scrim: $("#dp-scrim"),
    qc: $("#qc"), qcTop: $("#qc-top"), qcViewer: $("#qc-viewer"), qcBody: $("#qc-body"), qcFoot: $("#qc-foot"),
    overlay: $("#dp-overlay"), toast: $("#dp-toast"), app: $(".app"),
  };
  let view = null;
  const drawerBackground = [$(".app-header"), $("#side-nav"), el.main];
  const demo = $("#demo");

  // 详情抽屉在所有宽度下都是模态侧滑层: 背景 (顶栏, 导航, 列表) 置灰并 inert, Tab 在抽屉内循环.
  // 抽屉在 .app 内, 只隔离它的背景; 独立确认框在 .app 外, 打开时接管焦点.
  function syncModalState() {
    const modal = !el.drawer.hidden;
    el.scrim.hidden = !modal;
    if (modal !== el.drawer.hasAttribute("aria-modal")) {
      if (modal) el.drawer.setAttribute("aria-modal", "true");
      else el.drawer.removeAttribute("aria-modal");
      for (const region of drawerBackground) region.inert = modal;
      demo.hidden = modal;
    }
    document.documentElement.classList.toggle("is-modal-open", modal || el.app.inert);
    if (modal && !el.app.inert && !el.drawer.contains(document.activeElement)) {
      $('[data-k="dr-close"]', el.drawer)?.focus({ preventScroll: true });
    }
  }

  // 表头铺满整行且不滚动: 横向随行区同步, 右侧补上行区纵向滚动条的宽度以保持列对齐.
  // 列表每次渲染后与行区尺寸变化 (窗口) 时同步.
  const syncHead = () => { el.head.scrollLeft = el.rows.scrollLeft; };
  const syncTable = () => {
    el.head.style.setProperty("--dp-sbw", `${el.rows.offsetWidth - el.rows.clientWidth}px`);
    syncHead();
  };
  el.rows.addEventListener("scroll", syncHead, { passive: true });
  new ResizeObserver(syncTable).observe(el.rows);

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
    if (ui.drawer) patch(el.drawer, renderDrawer(d, ui));
    syncTable();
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
    // 打开时的展开过渡 (同采集页): 先加 modal--enter (透明 + 缩小), 强制回流后移除, 由 CSS transition 过渡到常态.
    const backdrop = dlg && !wasOpen ? el.overlay.querySelector(".modal-backdrop") : null;
    if (backdrop) {
      backdrop.classList.add("modal--enter");
      void backdrop.offsetWidth;
      backdrop.classList.remove("modal--enter");
    }
    el.app.inert = !!dlg;
    syncModalState();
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
