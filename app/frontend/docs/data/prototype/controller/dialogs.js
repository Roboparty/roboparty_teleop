// 独立确认层 (设计 §1.2, §4.2, §6): 标记已归档, 生成平滑版本, 两阶段清理. 打开时记住触发元素, 关闭后归还焦点.
import { hasErrors, validateArchive, validateSmooth } from "../mock/validate.js";
import { $ } from "../view/dom.js";
import { FOCUSABLE } from "./browser.js";
import { errText, fieldErrors } from "./runtime.js";

export function createDialogs({ backend, ui, render, run, toast, getView }) {
  function open(d) {
    ui.returnFocus = document.activeElement?.closest?.("[data-k]")?.getAttribute("data-k") || null;
    ui.menu = null;
    ui.dialog = d;
    render();
  }
  function focus() {
    const d = ui.dialog;
    const root = $("#dp-overlay .modal");
    if (!root) return;
    // 清理确认页: 初始焦点落在右上角关闭叉号, 防误敲 Enter.
    const target = d?.type === "cleanup" && d.step === "confirm" ? $('[data-k="dlg-close"]', root) : $("[data-autofocus]", root) || $(FOCUSABLE, root);
    target?.focus();
  }
  function close() {
    const d = ui.dialog;
    if (d?.jobId) {
      const job = backend.job(d.jobId);
      if (job?.finishedAt) backend.command("dismiss_notice", { id: `n_${job.id}` }); // 结果已在弹窗中展示
    }
    ui.dialog = null;
    render();
    const back = ui.returnFocus && $(`[data-k="${CSS.escape(ui.returnFocus)}"]`);
    (back || $(".dp-row.is-focus"))?.focus();
  }

  const lastOperator = () => getView()?.last_operator || ui.qc?.form.operator || "";

  function openArchive(id) {
    open({ type: "archive", id, legacy: backend.detail(id)?.legacy_schema, confirmed: false, operator: lastOperator(), location: "", errors: {} });
  }
  function openSmooth(id) {
    open({ type: "smooth", id, sigma: "60", gap: "100", errors: {} });
  }
  function openCleanup(targets, { scope = null, derivedIds = [] } = {}) {
    open({ type: "cleanup", step: "scope", targets, derivedIds, scopes: backend.cleanupScopes(targets, derivedIds), scope, ack: [], confirmText: "", error: null });
    if (scope) makePlan();
  }

  /** 单步表单弹窗: 就近校验 → 提交 → 成功关闭并提示, 失败把错误挂回字段. */
  async function submitForm(d, errors, name, args, okText) {
    d.errors = errors;
    if (hasErrors(errors)) return render();
    d.busy = true;
    await run(name, args, {
      key: "dialog",
      onOk: () => { ui.dialog = null; toast(okText, "ok"); },
      onError: (e) => { d.errors = fieldErrors(e); },
    });
    d.busy = false;
    return render();
  }

  // ---------- 两阶段清理 ----------
  /** 清理命令: 失败 (含只读拒绝) 显示在弹窗内; 成功且弹窗未被替换时进入下一步. */
  async function cleanupStep(d, name, args, onOk) {
    d.error = null;
    const res = await run(name, args, { key: "dialog", onError: (e) => { d.error = errText(e); } });
    d.busy = false;
    if (res?.ok && ui.dialog === d) {
      onOk(res);
      render();
      return focus();
    }
    if (res?.error?.code === "NOT_OPERATOR") d.error = errText(res.error);
    return render();
  }
  async function makePlan() {
    const d = ui.dialog;
    await cleanupStep(d, "cleanup_plan", { scope: d.scope, targets: d.derivedIds.length ? d.derivedIds : d.targets }, (res) => {
      Object.assign(d, { step: "confirm", plan: res.plan, ack: [], confirmText: "", showItems: undefined });
    });
  }
  async function executePlan() {
    const d = ui.dialog;
    await cleanupStep(d, "cleanup_execute", { planId: d.plan.plan_id, ack: d.ack, confirmText: d.confirmText }, (res) => {
      Object.assign(d, { step: "running", jobId: res.jobId });
    });
  }

  async function ok() {
    const d = ui.dialog;
    if (d?.type === "archive") {
      return submitForm(d, validateArchive(d), "archive", { id: d.id, confirmed: d.confirmed, operator: d.operator, location: d.location },
        "已标记归档 · 系统仅记录归档状态, 未拷贝或上传文件");
    }
    if (d?.type === "smooth") {
      return submitForm(d, validateSmooth(d), "smooth", { id: d.id, sigma_ms: d.sigma, gap_ms: d.gap }, "已开始生成平滑版本, 完成后显示在原录制下方");
    }
    if (d?.type !== "cleanup") return null;
    if (d.step === "scope" && d.scope) { d.busy = true; render(); return makePlan(); }
    if (d.step === "confirm") { d.busy = true; render(); await executePlan(); return render(); }
    return null;
  }

  const actions = {
    "dialog-cancel": close,
    "dialog-ok": ok,
    "dlg-ack": (el) => {
      const d = ui.dialog;
      const code = el.dataset.code;
      d.ack = el.checked ? [...new Set([...d.ack, code])] : d.ack.filter((c) => c !== code);
      render();
    },
    "dlg-toggle-items": () => {
      ui.dialog.showItems = !(ui.dialog.showItems ?? ui.dialog.plan.items.length <= 3);
      render();
    },
    "dlg-input": (el) => {
      if (el.type !== "checkbox" && el.type !== "radio") return;
      ui.dialog[el.dataset.field] = el.type === "checkbox" ? el.checked : el.value;
      render();
    },
  };
  const inputs = {
    "dlg-input": (t) => {
      if (t.type === "checkbox" || t.type === "radio") return;
      ui.dialog[t.dataset.field] = t.value;
      if (ui.dialog.errors) delete ui.dialog.errors[t.dataset.field];
      render();
    },
  };
  const submits = { "dialog-form": ok };

  return { open, focus, close, openArchive, openSmooth, openCleanup, actions, inputs, submits };
}
