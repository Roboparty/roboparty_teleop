import { $ } from "../view/dom.js";
import { PRECHECK_FIELDS, validatePrecheck } from "../view/precheck.js";
import { canEnterPrecheck, toggleCheck } from "./state.js";

// 键盘快捷键沿用电脑端终端键位 (4.4.4 规则 7). 只在页面获得焦点且不在输入框内时生效.
const SHORTCUTS = { b: "record_start", a: "follow", x: "restore", s: "stop_save", e: "publish_toggle", c: "calib_open" };
// 排除 tabindex="-1": 单选组的 roving tabindex (只有选中项在 Tab 序列中) 在模态框内同样生效.
const FOCUSABLE = ':is(button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]):not([tabindex="-1"])';

export function bindCaptureEvents({ backend, ui, getView, render, preview }) {
  // 页面提示一律写入"最近操作" (不弹浮动提示).
  const note = (text, level) => backend.note(text, level);

  // 发送命令: 硬限制把原因写入"最近操作", 软限制弹一次确认后带确认重发 (5.8 软限制的确认流程), 需先处理的阻塞项弹窗给出处理命令.
  // 弹窗关闭后焦点统一由 view/page.js 送回打开它的控件.
  async function run(cmd, args = {}) {
    const res = await backend.command(cmd, args);
    if (res.error) note(res.error, "warn");
    else if (res.confirm) {
      ui.dialog = {
        type: "confirm", title: res.confirm.title || "请确认", text: res.confirm.text, confirmLabel: res.confirm.confirmLabel,
        onOk: () => run(cmd, { ...args, confirmed: true }),
      };
      render();
    } else if (res.resolve) {
      // 先处理阻塞项 (如孤立录制): 确认后发送处理命令, 不重发原命令.
      const r = res.resolve;
      ui.dialog = { type: "confirm", title: r.title, text: r.text, confirmLabel: r.confirmLabel, onOk: () => run(r.cmd) };
      render();
    }
    return res;
  }

  function closeDialog() {
    ui.dialog = null;
    render();
  }

  const nav = (target) => note(`原型仅包含采集页, 未跳转到${target}`);

  // ---------- 弹出菜单 ("更多" 菜单, "标记异常" 弹层): 打开时焦点进入第一项, Esc 收起并回到触发按钮 ----------
  // 选择型菜单 (iOS 弹出按钮) 打开时焦点落在当前选中项. 菜单在可滚动的卡片内容里时, 只把菜单滚进可见范围 (nearest), 不跳动.
  function openMenu(name) {
    ui.menu = name;
    render();
    const pop = $(".menu__pop");
    pop?.scrollIntoView({ block: "nearest" });
    (pop?.querySelector("[aria-checked='true']") || pop?.querySelector("[role='menuitem'], button"))?.focus({ preventScroll: true });
  }
  function closeMenu({ restoreFocus = false } = {}) {
    const name = ui.menu;
    ui.menu = null;
    render();
    if (restoreFocus && name) $(`[data-menu="${name}"]`)?.focus();
  }
  function onMenuKey(ev) {
    const pop = ev.target.closest(".menu__pop");
    if (!pop) return false;
    const items = [...pop.querySelectorAll("[role='menuitem'], button")];
    const i = items.indexOf(ev.target);
    const vertical = pop.getAttribute("role") === "menu";
    const next = { ArrowDown: 1, ArrowUp: -1, ...(vertical ? {} : { ArrowRight: 1, ArrowLeft: -1 }) }[ev.key];
    if (next) { ev.preventDefault(); items[(i + next + items.length) % items.length].focus(); return true; }
    if (ev.key === "Home") { ev.preventDefault(); items[0].focus(); return true; }
    if (ev.key === "End") { ev.preventDefault(); items[items.length - 1].focus(); return true; }
    if (ev.key === "Tab") { ui.menu = null; render(); return true; } // Tab 离开菜单: 收起, 焦点按默认顺序移动
    return false;
  }

  // ---------- 单选 (role=radio): 方向键在组内切换并选中, 与原生单选按钮一致 ----------
  function onRadioKey(ev) {
    const el = ev.target;
    if (el.getAttribute?.("role") !== "radio") return false;
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[ev.key];
    if (!step) return false;
    const group = el.closest("[role='radiogroup']");
    const radios = [...group.querySelectorAll("[role='radio']")].filter((r) => !r.disabled);
    if (radios.length < 2) return false;
    ev.preventDefault();
    const target = radios[(radios.indexOf(el) + step + radios.length) % radios.length];
    target.focus();
    target.click();
    return true;
  }

  // ---------- 模态框焦点约束: 打开期间 Tab 只在窗内循环 (背景已设为 inert, 见 view/page.js) ----------
  function modalRoot() {
    if (preview.isOpen()) return $("#cp-float .pf");
    return $("#cp-overlay .modal, #cp-overlay .calib");
  }
  function trapTab(ev, root) {
    const items = [...root.querySelectorAll(FOCUSABLE)].filter((e) => e.getClientRects().length);
    ev.preventDefault();
    if (!items.length) return;
    const i = items.indexOf(document.activeElement);
    const next = i === -1 ? (ev.shiftKey ? items.length - 1 : 0) : (i + (ev.shiftKey ? -1 : 1) + items.length) % items.length;
    items[next].focus();
  }

  function onClick(ev) {
    const view = getView();
    const el = ev.target.closest("[data-act]");
    // 点击菜单外部时收起菜单.
    if (ui.menu && !ev.target.closest(".menu")) { ui.menu = null; render(); }
    if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") return;
    if (el.dataset.self && ev.target !== el) return; // 对话框背景: 只响应点在背景本身
    const act = el.dataset.act;
    switch (act) {
      case "cmd": {
        const cmd = el.dataset.cmd;
        ui.menu = null;
        if (cmd === "change_wearer") {
          ui.dialog = { type: "wearer", value: view.lastWearer };
          return render();
        }
        run(cmd);
        return render();
      }
      case "ui": return onUi(el);
      case "nav-closed": return nav(el.dataset.target);
      case "device": return run("select_device", { device: el.dataset.device });
      case "robot-mode": return run("select_robot_mode", { mode: el.dataset.mode });
      case "robot-ctrl": return run("robot_control", { action: el.dataset.action });
      // 标记异常是多选: 弹层保持打开, 焦点留在刚点的标签上, 便于连续标记多个.
      // 结果直接反映在标签的选中态与录制分区的标记列表上, 不再弹底部提示.
      case "mark": {
        const tag = el.dataset.tag;
        const on = el.getAttribute("aria-pressed") !== "true";
        run("mark", { tag, off: !on });
        render();
        $(`[data-k="mark-${CSS.escape(tag)}"]`)?.focus({ preventScroll: true });
        return;
      }
      case "rv-completion": ui.review.completion = el.dataset.value; return render();
      case "rv-tag": {
        const t = el.dataset.value;
        const tags = ui.review.tags;
        ui.review.tags = tags.includes(t) ? tags.filter((x) => x !== t) : [...tags, t];
        return render();
      }
      case "review": {
        ui.menu = null;
        const f = ui.review;
        const note = [f.tags.join(", "), f.note.trim()].filter(Boolean).join("; ");
        // 结果已写入"最近操作" (并体现在批次条计数), 不再弹提示.
        // 只提交标签仍选中的录制内标记 (取消标签 = 移除对应标记).
        const marks = (getView().review?.marks || []).filter((m) => f.tags.includes(m.tag));
        run(el.dataset.cmd, { completion: f.completion, tags: f.tags, marks, note });
        return render();
      }
      case "copy": return copyText(el.dataset.text);
      // 只读信息 (批次条已锁定的任务): 点击 / Enter 时把原因写入"最近操作" — 键盘与触屏也能读到, 不只靠悬停提示.
      case "note": return note(el.dataset.text);
      // iOS 弹出按钮 / 选择列表的选项 (批次前检查的穿戴者, 更换穿戴者弹窗).
      case "pick": {
        const { field, value } = el.dataset;
        if (field === "pc-wearer") {
          // 只改草稿; 选了别人时行尾提示"需重新标定", 开始本批次时才生效.
          ui.precheck.wearer = value;
          ui.menu = null;
          render();
          const trigger = $("#pc-wearer");
          trigger?.closest(".ios-row")?.scrollIntoView({ block: "nearest" });
          trigger?.focus({ preventScroll: true });
          return;
        }
        if (field === "dlg-wearer") { ui.dialog.value = value; return render(); }
        // 批次条的任务下拉: 草稿期间选择 / 改选, 开始本批次时锁定 (后端守卫).
        if (field === "bb-task") {
          ui.menu = null;
          run("task_select", { taskId: value });
          render();
          $("#bb-task")?.focus({ preventScroll: true });
          return;
        }
        return;
      }
      default:
    }
  }

  // 复制录制编号: 非安全上下文 (局域网 http) 没有剪贴板 API 时退回 execCommand, 都失败时给出提示.
  function copyText(text) {
    const fallback = () => {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
      const back = document.activeElement;
      document.body.append(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
      ta.remove();
      back?.focus?.({ preventScroll: true });
      note(ok ? "已复制录制编号" : "复制录制编号失败, 请手动选择编号", ok ? "info" : "warn");
    };
    if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(() => note("已复制录制编号"), fallback);
    else fallback();
  }

  function onUi(el) {
    const view = getView();
    switch (el.dataset.ui) {
      case "cl-toggle":
        toggleCheck(ui, view, el.dataset.id);
        return render();
      // 体验一段: 跳过批次前检查, 开始体验 (锁定) 后直接进入单段采集流程.
      case "trial-start":
        run("batch_start", {});
        return render();
      case "cl-continue":
        if (!canEnterPrecheck(view)) return;
        ui.precheckEntered = true;
        render();
        $("#cp-main .panel--precheck")?.focus();
        return;
      case "log-filter": ui.logFilter = el.dataset.filter; return render();
      case "menu":
        if (ui.menu === el.dataset.menu) return closeMenu();
        return openMenu(el.dataset.menu);
      // 横幅上的"标记异常": 打开录制分区里的标记弹层 (录制中才有该按钮), 与点"标记异常"按钮的行为相同.
      case "mark-open": {
        const btn = document.querySelector('[data-k="mark"]:not([disabled])');
        if (!btn) return;
        btn.scrollIntoView({ block: "nearest" });
        return openMenu("mark");
      }
      case "recheck": {
        const title = $("#cl-title");
        if (title) { title.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
        ui.dialog = { type: "recheck" };
        return render();
      }
      case "dialog-cancel": return closeDialog();
      case "dialog-ok": { const d = ui.dialog; closeDialog(); d.onOk && d.onOk(); return; }
      case "wearer-ok": {
        const d = ui.dialog;
        closeDialog();
        run("change_wearer", { wearer: d.value }); // 后果 (需重新标定并核对预览) 由日志记录
        return;
      }
      case "board-start-open": {
        ui.dialog = { type: "start-board", password: "robo", ego: Boolean(view.boardServices?.defaultEgo), error: "" };
        return render();
      }
      case "board-start-ok": {
        return submitStartBoard(view);
      }
      case "pv-reload": {
        note("已重新加载预览画面 (不重启遥操)");
        backend.demo.previewState("loading");
        setTimeout(() => backend.demo.previewState("live"), 350);
        return;
      }
      case "batch-start": {
        const p = ui.precheck;
        p.errors = validatePrecheck(p);
        const first = PRECHECK_FIELDS.find(([key]) => p.errors[key]);
        if (first) {
          render();
          $(`#${first[1]}`)?.focus();
          return;
        }
        run("batch_start", { target: p.target, wearer: p.wearer, meta: { instruction: p.instruction, scene: p.scene, hands: p.hands, maxSec: p.maxSec, note: p.note } }).then((r) => {
          if (r.field) { p.errors = { [r.field]: r.error }; render(); }
        });
        return render();
      }
      case "pc-hands": ui.precheck.hands = el.dataset.value; return render();
      case "float-open": return preview.open(el.matches("button") ? el : null);
      case "float-close": return preview.close();
      case "fullscreen": {
        const host = el.closest(".cp-grid__main, .cp-grid__side");
        if (document.fullscreenElement) document.exitFullscreen();
        else host?.requestFullscreen?.();
        return;
      }
      case "wizard-finish":
        nav("数据页 (正式版会跳转并筛选本批次)");
        run("wizard_close");
        return;
      default:
    }
  }

  // 批次条行内编辑 (批次名): 草稿存在 ui.nameDraft, 渲染时保留; 保存只在值真的变了时发命令.
  // 任务不在这里编辑: 用批次条的任务下拉选择, 开始本批次后锁定.
  const INLINE = {
    "bb-name": { draft: "nameDraft", field: "name", save: (name) => run("batch_rename", { name }) },
  };
  function commitInline(key) {
    const f = INLINE[key];
    if (ui[f.draft] == null) return;
    const value = ui[f.draft].trim();
    const prev = getView().batch?.[f.field];
    ui[f.draft] = null;
    // 草稿不触发重绘, patch() 可能判定标记未变而跳过 — 直接把输入框写回最终值 (空值或未改动即还原).
    const input = document.getElementById(key);
    if (input) input.value = value || prev || "";
    if (!value) note("批次名不能为空, 已还原", "warn");
    if (value && value !== prev) f.save(value);
    render();
  }
  function onFocusOut(ev) {
    const key = ev.target.dataset?.input;
    if (!INLINE[key]) return;
    // patch() 重绘时会替换输入框并把焦点还给新节点 — 这不是用户离开, 不保存.
    setTimeout(() => { if (document.activeElement?.dataset?.input !== key) commitInline(key); });
  }

  function submitStartBoard(view) {
    const d = ui.dialog;
    if (!d || d.type !== "start-board") return;
    const bs = view.boardServices || {};
    const requiresPassword = bs.requiresPassword ?? true;
    const robotUser = bs.robotUser || "robo";
    if (requiresPassword && !d.password) {
      d.error = `请输入板端 SSH 用户 ${robotUser} 的密码.`;
      return render();
    }
    const payload = { ego: !!d.ego };
    if (requiresPassword) {
      payload.password = d.password;
      payload.require_password = true;
    }
    closeDialog();
    run("board_services_start", payload);
  }

  function onSubmit(ev) {
    if (ev.target?.dataset?.act === "board-start-form") {
      ev.preventDefault();
      submitStartBoard(getView());
    }
  }

  function onChange(ev) {
    const el = ev.target;
    const act = el.dataset.act;
    if (act === "check") return run("set_check", { field: el.dataset.field, value: el.checked });
    if (act === "calib-ready") return run("calib_ready", { value: el.checked });
    if (act === "wizard") return run("wizard_set", { field: el.dataset.field, value: el.checked });
    if (act === "board-ego" && ui.dialog?.type === "start-board") {
      ui.dialog.ego = el.checked;
      return render();
    }
  }
  // 批次前检查: 修改出错的字段即清除该字段的错误.
  const PC_INPUTS = { "pc-target": "target", "pc-instr": "instruction", "pc-scene": "scene", "pc-maxsec": "maxSec", "pc-note": "note" };
  function onInput(ev) {
    const el = ev.target;
    const key = el.dataset.input;
    if (PC_INPUTS[key]) {
      const field = PC_INPUTS[key];
      ui.precheck[field] = el.value;
      const errors = ui.precheck.errors || {};
      // 清除错误时需要重绘.
      if (errors[field]) { ui.precheck.errors = { ...errors, [field]: null }; render(); }
      return;
    }
    switch (key) {
      case "bb-name": ui.nameDraft = el.value; break;
      case "rv-note": ui.review.note = el.value; break;
      case "board-password":
        if (ui.dialog?.type === "start-board") {
          ui.dialog.password = el.value;
          if (ui.dialog.error) ui.dialog.error = "";
          render();
        }
        break;
      default:
    }
  }

  function onKey(ev) {
    const view = getView();
    const inline = INLINE[ev.target.dataset?.input];
    if (inline) {
      if (ev.key === "Enter" && !ev.isComposing) { ev.preventDefault(); ev.target.blur(); return; }
      if (ev.key === "Escape") { ui[inline.draft] = null; ev.target.value = view.batch?.[inline.field] ?? ""; ev.target.blur(); return; }
    }
    if (ev.key === "Escape") {
      if (preview.isOpen()) { preview.close(); return; }
      if (ui.menu) { closeMenu({ restoreFocus: true }); return; }
      if (ui.dialog) { closeDialog(); return; }
      if (view.calib) {
        // 标定进行中 (倒计时, 采集, 等待结果) 不用 Esc 中止, 避免误触作废本次标定; 取消需点右上角叉号.
        if (view.calib.stage > 1 && view.calib.stage < 5) { note("标定进行中, 如需中止请点右上角「取消标定」"); return; }
        run("calib_close");
        return;
      }
      if (view.wizard && !view.wizard.exiting && !view.wizard.exited && view.wizard.boardServices?.busyAction !== "stop") { run("wizard_close"); return; }
      return;
    }
    if (ev.key === "Tab") {
      const root = modalRoot();
      if (root) { trapTab(ev, root); return; }
    }
    if (preview.isOpen()) return; // 展开预览是模态的: 页面快捷键暂停.
    if (ui.menu && onMenuKey(ev)) return;
    if (onRadioKey(ev)) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return;
    const tag = ev.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ev.target.isContentEditable) return;
    if (ev.target.closest?.(".menu__pop")) return;
    if (ui.dialog || view.calib || view.wizard) return;
    const cmd = SHORTCUTS[ev.key.toLowerCase()];
    if (!cmd) return;
    // C 只对 PN-Link 生效 (PICO 在头显内校准), 用 PICO 时与其他被拒绝的快捷键一样把原因写入"最近操作";
    // 未选设备等情况交给守卫 (与准备清单, 更多菜单的标定入口相同), 被拒绝时同样写入原因.
    if (cmd === "calib_open" && view.demo.device === "pico") {
      ev.preventDefault();
      note("快捷键 C 仅用于 PN-Link 标定. PICO 请在头显内校准", "warn");
      return;
    }
    ev.preventDefault();
    run(cmd, { who: "操作员 (键盘)" });
  }

  // 数值行 (.ios-num) 的输入框按内容自适应宽度, 占位"不限"之后的空白属于外层容器而非输入框;
  // 点到这片空白 (或单位文字) 时把焦点交给输入框, 光标置于末尾, 行聚焦框照常出现.
  function onNumPointerDown(ev) {
    if (ev.button !== 0) return;
    const box = ev.target.closest?.(".ios-num");
    if (!box) return;
    const input = box.querySelector("input");
    if (!input || ev.target === input || input.disabled) return;
    ev.preventDefault();
    input.focus();
    const end = input.value.length;
    input.setSelectionRange(end, end);
  }

  document.addEventListener("pointerdown", onNumPointerDown);
  document.addEventListener("click", onClick);
  document.addEventListener("change", onChange);
  document.addEventListener("input", onInput);
  document.addEventListener("submit", onSubmit);
  document.addEventListener("keydown", onKey);
  document.addEventListener("focusout", onFocusOut);
}
