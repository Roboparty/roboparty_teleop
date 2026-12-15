// 详情抽屉 (设计 §4): 打开 / 收起 / 切换录制, 分节展开, 记录单补填与修订.
import { hasErrors, validateSheet } from "../mock/validate.js";
import { $ } from "../view/dom.js";
import { isNarrow } from "./browser.js";
import { fieldErrors } from "./runtime.js";

export function createDrawer({ backend, ui, el, render, run, toast }) {
  const fresh = (id) => ({ id, open: {}, sheetForm: null, sheetErrors: null });
  const body = () => el.drawer.querySelector(".dp-dr__body");

  function startSheet() {
    const d = backend.detail(ui.drawer.id);
    if (!d?.sheet.mode) return false;
    ui.drawer.sheetForm = { ...d.sheet.defaults };
    ui.drawer.sheetErrors = null;
    return true;
  }

  /** section: 滚动到的分节; sheet: 直接进入记录单编辑; tl: 展开的时间线阶段. */
  function open(id, { section = null, sheet = false, tl = null } = {}) {
    const same = ui.drawer?.id === id;
    if (!same) ui.drawer = fresh(id);
    if (tl) ui.drawer.open.tl = tl;
    if (section === "paths") ui.drawer.open.paths = true;
    if (sheet) startSheet();
    ui.focusId = id;
    ui.menu = null;
    render();
    if (section) requestAnimationFrame(() => document.getElementById(`dp-sec-${section}`)?.scrollIntoView({ block: "start" }));
    else if (!same && body()) body().scrollTop = 0;
    if (isNarrow()) $('[data-k="dr-close"]', el.drawer)?.focus();
    else if (sheet) requestAnimationFrame(() => $('[data-k="sh-wearer"]', el.drawer)?.focus({ preventScroll: true }));
  }

  function close() {
    const id = ui.drawer?.id;
    ui.drawer = null;
    ui.menu = null;
    render();
    if (id) $(`[data-k="row-${CSS.escape(id)}"]`)?.focus();
  }

  /** 键盘逐行浏览时抽屉跟随切换, 不移动焦点. */
  function follow(id) {
    if (ui.drawer && ui.drawer.id !== id) ui.drawer = fresh(id);
  }
  function scrollTop() {
    if (body()) body().scrollTop = 0;
  }

  async function submitSheet() {
    const f = ui.drawer.sheetForm;
    ui.drawer.sheetErrors = validateSheet(f);
    if (hasErrors(ui.drawer.sheetErrors)) return render();
    return run("supplement", { id: ui.drawer.id, ...f }, {
      onOk: (r) => { ui.drawer.sheetForm = null; toast(`记录单已保存 (第 ${r.revision} 版)`, "ok"); },
      onError: (e) => { ui.drawer.sheetErrors = fieldErrors(e); },
    });
  }

  const actions = {
    row: (el) => open(el.dataset.id, { section: el.dataset.section || null }),
    open: (el) => open(el.dataset.id),
    "drawer-close": close,
    "dr-toggle": (el) => {
      const { key, value } = el.dataset;
      if (key === "tl") ui.drawer.open.tl = ui.drawer.open.tl === value ? null : value;
      else ui.drawer.open[key] = !ui.drawer.open[key];
      render();
    },
    "sheet-open": () => {
      startSheet();
      render();
      $('[data-k="sh-wearer"]')?.focus();
    },
    "sheet-cancel": () => {
      ui.drawer.sheetForm = null;
      ui.drawer.sheetErrors = null;
      render();
      $('[data-k="sh-open"]')?.focus();
    },
    "sheet-input": (el) => {
      if (el.type !== "radio") return;
      ui.drawer.sheetForm.outcome = el.value;
      render();
    },
  };
  const inputs = {
    "sheet-input": (t) => { if (t.type !== "radio") ui.drawer.sheetForm[t.dataset.field] = t.value; },
  };
  const submits = { "sheet-form": submitSheet };

  return { open, close, follow, scrollTop, actions, inputs, submits };
}
