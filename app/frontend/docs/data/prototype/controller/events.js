// 事件分发: 文档级 click / input / change / submit / keydown 委托, 按元素的 data-act 查各功能模块注册的处理函数.
// 新增交互只需在对应功能模块的 actions / inputs / changes / submits 中登记, 不改这里.
import { createDialogs } from "./dialogs.js";
import { createDrawer } from "./drawer.js";
import { createKeyboard } from "./keyboard.js";
import { createList } from "./list.js";
import { createQc } from "./qc.js";
import { createRuntime } from "./runtime.js";

/** 合并各模块的处理表; 同一 data-act 只能有一个处理者. */
function merge(kind, modules) {
  const out = {};
  for (const m of modules) {
    for (const [act, fn] of Object.entries(m[kind] || {})) {
      if (out[act]) throw new Error(`data-act "${act}" 的 ${kind} 处理重复登记`);
      out[act] = fn;
    }
  }
  return out;
}

export function bindEvents({ backend, ui, el, render, navigate, getView, listHash, qcHash }) {
  const base = { backend, ui, el, render, navigate, getView, listHash, qcHash };
  const runtime = createRuntime(base);
  const shared = { ...base, ...runtime };
  const drawer = createDrawer(shared);
  const dialogs = createDialogs(shared);
  const qc = createQc(shared);
  const list = createList({ ...shared, drawer, dialogs });
  const keyboard = createKeyboard({ ...shared, drawer, dialogs });

  const modules = [runtime, drawer, dialogs, qc, list];
  const actions = merge("actions", modules);
  const inputs = merge("inputs", modules);
  const changes = merge("changes", modules);
  const submits = merge("submits", modules);

  function onClick(ev) {
    const t = ev.target;
    if (ui.menu && !t.closest(".menu")) { ui.menu = null; render(); }
    const target = t.closest("[data-act]");
    if (!target || target.disabled) return;
    if (target.dataset.self && t !== target) return; // 弹窗遮罩: 只响应点在遮罩本身
    actions[target.dataset.act]?.(target, ev);
  }
  const onInput = (ev) => inputs[ev.target.dataset?.act]?.(ev.target);
  const onChange = (ev) => changes[ev.target.dataset?.act]?.(ev.target);
  function onSubmit(ev) {
    const form = ev.target.closest("form");
    if (!form) return;
    ev.preventDefault();
    submits[form.dataset.act]?.(form);
  }

  document.addEventListener("click", onClick);
  document.addEventListener("input", onInput);
  document.addEventListener("change", onChange);
  document.addEventListener("submit", onSubmit);
  document.addEventListener("keydown", keyboard.onKey);
  addEventListener("pagehide", qc.release);
  backend.subscribe(qc.sync);

  return {
    enterQc: qc.enter,
    leaveQc: qc.leave,
    focusDialog: dialogs.focus,
    /** 演示面板切换场景: 清空页面临时状态, 质检页回到列表. */
    resetTransient() {
      qc.stopPlay();
      Object.assign(ui, { selection: new Set(), drawer: null, dialog: null, menu: null, toast: null, noticeOpen: {}, focusId: null });
      if (ui.route.name === "qc") navigate(listHash(ui.params));
    },
  };
}
