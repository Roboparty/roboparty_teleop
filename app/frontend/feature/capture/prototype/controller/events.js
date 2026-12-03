import { $, toast } from "../view/dom.js";
import { canEnterPrecheck, toggleCheck } from "./state.js";

// 键盘快捷键沿用电脑端终端键位 (4.4.4 规则 7). 只在页面获得焦点且不在输入框内时生效.
const SHORTCUTS = { b: "record_start", a: "follow", x: "restore", s: "stop_save", e: "publish_toggle", c: "calib_open" };

export function bindCaptureEvents({ backend, ui, getView, render, preview }) {
  // 发送命令: 硬限制提示原因, 软限制弹一次确认后带确认重发 (5.8 软限制的确认流程).
  async function run(cmd, args = {}) {
    const res = await backend.command(cmd, args);
    if (res.error) toast(res.error, "warn");
    else if (res.confirm) {
      ui.dialog = {
        type: "confirm", title: "请确认", text: res.confirm.text, confirmLabel: res.confirm.confirmLabel,
        onOk: () => run(cmd, { ...args, confirmed: true }),
        returnFocus: document.activeElement,
      };
      render();
    }
    return res;
  }

  function closeDialog() {
    const d = ui.dialog;
    ui.dialog = null;
    render();
    if (d && d.returnFocus && document.contains(d.returnFocus)) d.returnFocus.focus();
  }

  const nav = (target) => toast(`原型仅包含采集页, 未跳转到${target}.`);

  function onClick(ev) {
    const view = getView();
    const el = ev.target.closest("[data-act]");
    // 点击菜单外部时收起菜单.
    if (ui.menu && !ev.target.closest(".menu")) { ui.menu = null; render(); }
    if (!el || el.disabled) return;
    if (el.dataset.self && ev.target !== el) return; // 对话框背景: 只响应点在背景本身
    const act = el.dataset.act;
    switch (act) {
      case "cmd": {
        const cmd = el.dataset.cmd;
        ui.menu = null;
        if (cmd === "change_wearer") {
          const g = view.more.change_wearer;
          if (g && g.hard) return toast(g.hard, "warn");
          ui.dialog = { type: "wearer", value: view.lastWearer, returnFocus: el };
          return render();
        }
        if (el.dataset.confirm) {
          ui.dialog = { type: "confirm", title: "停止并保存这段录制?", text: "页面将接管这段录制并发送停止请求, 再等待最终保存结果. 保存后机器人可能仍在跟随, 请先复原, 并在数据页补记.", confirmLabel: "停止并保存", onOk: () => run(cmd), returnFocus: el };
          return render();
        }
        run(cmd).then((res) => {
          if (cmd === "wizard_close" && res.finished) toast("批次已结束. 页面回到准备清单.");
        });
        return render();
      }
      case "ui": return onUi(el);
      case "nav-closed": return nav(el.dataset.target);
      case "device": return run("select_device", { device: el.dataset.device });
      case "robot-mode": return run("select_robot_mode", { mode: el.dataset.mode });
      case "mark":
        ui.menu = null;
        run("mark", { tag: el.dataset.tag }).then((r) => { if (r.ok) toast(`已标记 ${el.dataset.tag} · 录制内 ${r.at}`); });
        return render();
      case "rv-completion": ui.review.completion = el.dataset.value; return render();
      case "rv-tag": {
        const t = el.dataset.value;
        const tags = ui.review.tags;
        ui.review.tags = tags.includes(t) ? tags.filter((x) => x !== t) : [...tags, t];
        return render();
      }
      case "review": {
        const f = ui.review;
        const note = [f.tags.join(", "), f.note.trim()].filter(Boolean).join("; ");
        run(el.dataset.cmd, { completion: f.completion, wearer: f.wearer, tags: f.tags, note }).then((r) => {
          if (r.ok) toast({ accept: "已确认, 准备下一段", defer: "已计入待补记, 可在数据页补填", redo: "已标记需重采, 批次条待重采 +1" }[el.dataset.cmd]);
        });
        return;
      }
      case "copy":
        navigator.clipboard?.writeText(el.dataset.text).then(() => toast("已复制录制编号"), () => toast("复制失败, 请手动选择编号", "warn"));
        return;
      default:
    }
  }

  function onUi(el) {
    const view = getView();
    switch (el.dataset.ui) {
      case "cl-toggle":
        toggleCheck(ui, view, el.dataset.id);
        return render();
      case "cl-continue":
        if (!canEnterPrecheck(view)) return;
        ui.precheckEntered = true;
        render();
        $("#cp-main .panel--precheck")?.focus();
        return;
      case "log-filter": ui.logFilter = el.dataset.filter; return render();
      case "menu": ui.menu = ui.menu === el.dataset.menu ? null : el.dataset.menu; return render();
      // 横幅上的"标记异常": 打开录制分区里的标记弹层 (录制中才有该按钮).
      case "mark-open": {
        if (!document.querySelector('[data-k="mark"]:not([disabled])')) return;
        ui.menu = "mark";
        render();
        const btn = document.querySelector('[data-k="mark"]');
        btn.scrollIntoView({ block: "nearest" });
        document.querySelector('.menu__pop .chip')?.focus();
        return;
      }
      case "recheck": {
        const title = $("#cl-title");
        if (title) { title.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
        ui.dialog = { type: "recheck", returnFocus: el };
        return render();
      }
      case "dialog-cancel": return closeDialog();
      case "dialog-ok": { const d = ui.dialog; closeDialog(); d.onOk && d.onOk(); return; }
      case "wearer-ok": {
        const d = ui.dialog;
        closeDialog();
        run("change_wearer", { wearer: d.value }).then(() => toast(`已更换穿戴者为 ${d.value}, 请重新标定并核对预览`));
        return;
      }
      case "edit": {
        const f = el.dataset.field;
        ui.edit = { field: f, value: view.batch[f] };
        render();
        const input = document.querySelector(`[data-k="edit-${f}"]`);
        input && (input.focus(), input.select());
        return;
      }
      case "edit-cancel": ui.edit = null; render(); document.querySelector('[data-k="bb-task"]')?.focus(); return;
      case "edit-save": return saveEdit();
      case "batch-start": {
        const p = ui.precheck;
        run("batch_set_target", { target: p.target });
        run("batch_start", { task: p.task, meta: { instruction: p.instruction, scene: p.scene, hands: p.hands, maxSec: p.maxSec, note: p.note } }).then((r) => r.ok && toast("本批次已开始, 可以开始录制"));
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
        run("wizard_close").then((r) => r.finished && toast("批次已结束. 页面回到准备清单."));
        return;
      default:
    }
  }

  function saveEdit() {
    const e = ui.edit;
    if (!e) return;
    ui.edit = null;
    run("task_apply", { task: e.value }).then((r) => r.ok && toast("任务名已生效"));
    render();
  }

  // 批次名行内编辑: 草稿存在 ui.nameDraft, 渲染时保留; 保存只在值真的变了时发命令.
  function commitName() {
    if (ui.nameDraft == null) return;
    const name = ui.nameDraft.trim();
    const prev = getView().batch?.name;
    ui.nameDraft = null;
    // 草稿不触发重绘, patch() 可能判定标记未变而跳过 — 直接把输入框写回最终值 (空名或未改动即还原).
    const input = document.getElementById("bb-name");
    if (input) input.value = name || prev || "";
    if (name && name !== prev) run("batch_rename", { name }).then((r) => r.ok && toast("批次名已保存"));
    render();
  }
  function onFocusOut(ev) {
    if (ev.target.dataset?.input !== "bb-name") return;
    // patch() 重绘时会替换输入框并把焦点还给新节点 — 这不是用户离开, 不保存.
    setTimeout(() => { if (document.activeElement?.dataset?.input !== "bb-name") commitName(); });
  }

  function onChange(ev) {
    const el = ev.target;
    const act = el.dataset.act;
    if (act === "check") return run("set_check", { field: el.dataset.field, value: el.checked });
    if (act === "calib-ready") return run("calib_ready", { value: el.checked });
    if (act === "wizard") return run("wizard_set", { field: el.dataset.field, value: el.checked });
    if (el.dataset.input === "rv-wearer") { ui.review.wearer = el.value; return render(); }
    if (el.dataset.input === "dlg-wearer") { ui.dialog.value = el.value; return render(); }
  }
  function onInput(ev) {
    const el = ev.target;
    switch (el.dataset.input) {
      case "edit": ui.edit.value = el.value; break;
      case "bb-name": ui.nameDraft = el.value; break;
      case "pc-task": ui.precheck.task = el.value; render(); break; // 任务名改动时行尾显示"将重启遥操"
      case "pc-target": ui.precheck.target = el.value; break;
      case "pc-instr": ui.precheck.instruction = el.value; break;
      case "pc-scene": ui.precheck.scene = el.value; break;
      case "pc-maxsec": ui.precheck.maxSec = el.value; break;
      case "pc-note": ui.precheck.note = el.value; break;
      case "rv-note": ui.review.note = el.value; break;
      default:
    }
  }

  function onKey(ev) {
    const view = getView();
    if (ev.target.dataset?.input === "bb-name") {
      if (ev.key === "Enter" && !ev.isComposing) { ev.preventDefault(); ev.target.blur(); return; }
      if (ev.key === "Escape") { ui.nameDraft = null; ev.target.value = view.batch?.name ?? ""; ev.target.blur(); return; }
    }
    if (ev.key === "Escape") {
      if (preview.isOpen()) { preview.close(); return; }
      if (ui.menu) { ui.menu = null; render(); return; }
      if (ui.edit) { ui.edit = null; render(); return; }
      if (ui.dialog) { closeDialog(); return; }
      if (view.calib) { run("calib_close"); return; }
      if (view.wizard && !view.wizard.exited) { run("wizard_close"); return; }
      return;
    }
    if (preview.isOpen()) {
      // 展开预览是模态的: 焦点留在窗内 (窗内只有收起按钮), 页面快捷键暂停.
      if (ev.key === "Tab") { ev.preventDefault(); preview.focusClose(); }
      return;
    }
    if (ev.key === "Enter" && ev.target.dataset && ev.target.dataset.input === "edit") { ev.preventDefault(); saveEdit(); return; }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return;
    const tag = ev.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ev.target.isContentEditable) return;
    if (ui.dialog || view.calib || view.wizard) return;
    const cmd = SHORTCUTS[ev.key.toLowerCase()];
    if (!cmd) return;
    if (cmd === "calib_open" && view.checks.find((check) => check.deviceSelect)?.deviceSelect.value !== "pnlink") return;
    ev.preventDefault();
    run(cmd, { who: "操作员 (键盘)" });
  }

  document.addEventListener("click", onClick);
  document.addEventListener("change", onChange);
  document.addEventListener("input", onInput);
  document.addEventListener("keydown", onKey);
  document.addEventListener("focusout", onFocusOut);
}
