// 控制器共用能力 (轻提示, 命令执行, 路由参数, 弹层菜单, 复制) 与外壳级动作 (接管操作, 诊断入口).
import { $ } from "../view/dom.js";
import { copyText } from "./browser.js";

/** ErrorDetail → 对象 + 问题 + 下一步. */
export const errText = (e) => `${e.object && e.object !== "当前窗口" ? `${e.object}: ` : ""}${e.problem}${e.next_step && e.next_step !== "—" ? `. ${e.next_step}` : ""}`;

/** ErrorDetail → 表单字段错误 (校验失败带 fields; 其他错误挂到对应字段或表单底部). */
export const fieldErrors = (e) => e.fields || { [e.field || "form"]: errText(e) };

export function createRuntime({ backend, ui, render, navigate, listHash }) {
  let toastTimer = 0;

  function toast(text, level = "info") {
    ui.toast = { text, level };
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { ui.toast = null; render(); }, 4500);
    render();
  }
  const toastError = (e) => toast(errText(e), e.code === "NOT_OPERATOR" ? "warn" : "error");

  /** 发送命令: 处理中防重复提交; 失败时交给 onError, 只读拒绝与未处理的错误统一轻提示. */
  async function run(name, args, { key = name, onOk, onError } = {}) {
    if (ui.busy.has(key)) return null;
    ui.busy.add(key);
    render();
    const res = await backend.command(name, args);
    ui.busy.delete(key);
    if (res.error) (onError && res.error.code !== "NOT_OPERATOR" ? onError(res.error) : toastError(res.error));
    else onOk?.(res);
    render();
    return res;
  }

  function setParams(patch) {
    Object.assign(ui.params, patch);
    navigate(listHash(ui.params), { replace: true });
  }

  function openMenu(name) {
    ui.menu = name;
    render();
    ($(".menu__pop [aria-checked='true']") || $(".menu__pop [role^='menuitem']"))?.focus({ preventScroll: true });
    $(".menu__pop")?.scrollIntoView({ block: "nearest" });
  }
  function closeMenu({ restore = false } = {}) {
    const name = ui.menu;
    ui.menu = null;
    render();
    if (restore && name) $(`[data-menu="${CSS.escape(name)}"]`)?.focus();
  }

  /** 复制并反馈: 有 key 时按钮短暂显示"已复制"; 失败时提示手动选择. */
  async function copy(text, key = null) {
    const ok = await copyText(text);
    if (key) {
      ui.copied = ok ? key : null;
      setTimeout(() => { if (ui.copied === key) { ui.copied = null; render(); } }, 1500);
      render();
    }
    if (!ok) toast("复制失败, 请手动选择文本", "warn");
    return ok;
  }

  const actions = {
    menu: (el) => (ui.menu === el.dataset.menu ? closeMenu() : openMenu(el.dataset.menu)),
    copy: (el) => copy(el.dataset.text, el.dataset.copyKey),
    claim: () => run("claim_operator", {}, { onOk: () => toast("已接管操作, 本窗口可执行写操作", "ok") }),
    diag: (el) => toast(`原型未包含设置页; 正式实现跳转到 /settings?diag=${el.dataset.diag} 并定位对应自检项`, "info"),
    "goto-capture": () => toast("原型只包含数据页; 正式实现点击后切回 /capture 回到正在进行的录制", "info"),
  };

  return { toast, toastError, run, setParams, openMenu, closeMenu, copy, actions };
}
