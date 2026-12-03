import { attr, esc, icon, spin } from "./markup.js";
import { renderChecklist } from "./checklist.js";
import { renderCalib } from "./calibration.js";

function renderConfirm(d) {
  return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal" role="alertdialog" aria-modal="true" aria-labelledby="dlg-title" aria-describedby="dlg-text">
    <h3 class="modal__title" id="dlg-title">${esc(d.title || "请确认")}</h3>
    <p class="modal__text" id="dlg-text">${esc(d.text)}</p>
    <div class="modal__foot"><button type="button" class="btn btn--secondary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel" data-autofocus>取消</button>
    <button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-ok" data-k="dlg-ok">${esc(d.confirmLabel || "确认")}</button></div></div></div>`;
}
function renderRecheck(v) {
  return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal modal--wide" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
    <h3 class="modal__title" id="dlg-title">就绪检查 · 复查</h3>
    <p class="help" style="margin-bottom:12px">每段开录前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿. 人工项不需要重做.</p>
    ${renderChecklist(v, { inDialog: true })}
    <div class="modal__foot"><button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-close" data-autofocus>关闭</button></div></div></div>`;
}
function renderWearer(v, d) {
  return `<div class="modal-backdrop" data-act="ui" data-ui="dialog-cancel" data-self="1"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
    <h3 class="modal__title" id="dlg-title">更换穿戴者</h3>
    <p class="modal__text">更换穿戴者后需重新${v.demo.device === "pico" ? "在头显内校准" : "标定"}, 并重新核对预览.</p>
    <label class="rv-label" for="dlg-wearer" style="display:block;margin-bottom:6px;font-size:12px;color:var(--rp-text-secondary)">新的穿戴者</label>
    <select class="input" id="dlg-wearer" data-input="dlg-wearer" data-k="dlg-wearer" data-autofocus>${v.wearers.map((w) => `<option${attr(w === d.value, "selected")}>${esc(w)}</option>`).join("")}</select>
    <div class="modal__foot"><button type="button" class="btn btn--secondary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel">取消</button>
    <button type="button" class="btn btn--primary" data-act="ui" data-ui="wearer-ok" data-k="dlg-ok"${attr(d.value === v.lastWearer, "disabled")}>更换</button></div></div></div>`;
}
function renderWizard(v) {
  const w = v.wizard;
  const st = (i) => {
    const done = [w.step1.pass, w.robotSupported, w.exited, w.boardClosed, false][i - 1];
    const unlocked = [true, w.step1.pass, w.step1.pass && w.robotSupported, w.exited, w.exited && w.boardClosed][i - 1];
    return { done, unlocked, cls: done ? "is-done" : unlocked ? "is-current" : "is-locked" };
  };
  const dot = (i, s) => `<span class="beat__dot" aria-hidden="true">${s.done ? icon("check", "ico--sm") : i}</span>`;
  const s1 = st(1), s2 = st(2), s3 = st(3), s4 = st(4), s5 = st(5);
  const sm = w.summary;
  return `<div class="modal-backdrop"><div class="modal modal--wide" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
    <h3 class="modal__title" id="dlg-title">结束批次 ${esc(sm.batch)}</h3>
    <p class="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
    <ol class="wz">
      <li class="wz-step ${s1.cls}">${dot(1, s1)}<div><h4>核对录制 <span class="tag">自动</span></h4><p>${esc(w.step1.text)}</p>
        ${w.step1.wrapUp ? `<button type="button" class="btn btn--primary btn--sm" data-act="cmd" data-cmd="wrap_up" data-k="wz-wrap">一键收尾</button>` : ""}</div></li>
      <li class="wz-step ${s2.cls}">${dot(2, s2)}<div><h4>支撑机器人并失能 <span class="tag">人工</span></h4>
        <label class="check"><input type="checkbox" data-act="wizard" data-field="robotSupported" data-k="wz-2"${attr(w.robotSupported, "checked")}${attr(!s2.unlocked || w.exited, "disabled")}>已按实机流程支撑机器人, 并用板端手柄停止推理, 失能</label></div></li>
      <li class="wz-step ${s3.cls}">${dot(3, s3)}<div><h4>退出遥操 <span class="tag">自动执行</span></h4>
        <p class="help" style="margin-bottom:8px">退出遥操不会停止板端录制. 前置核对已保证没有进行中的录制.</p>
        ${w.exited ? `<p style="color:var(--rp-ok);margin:0">已退出遥操</p>` : `<button type="button" class="btn btn--primary btn--sm${w.exiting ? " is-busy" : ""}" data-act="cmd" data-cmd="exit_teleop" data-k="wz-exit"${attr(!s3.unlocked || w.exiting, "disabled")}>${w.exiting ? spin + "退出中…" : "退出遥操"}</button>`}</div></li>
      <li class="wz-step ${s4.cls}">${dot(4, s4)}<div><h4>板端关闭采集服务 <span class="tag">人工</span></h4>
        <label class="check"><input type="checkbox" data-act="wizard" data-field="boardClosed" data-k="wz-4"${attr(w.boardClosed, "checked")}${attr(!s4.unlocked, "disabled")}>板端已关闭遥操并退出采集服务</label></div></li>
      <li class="wz-step ${s5.cls}">${dot(5, s5)}<div><h4>本批次摘要</h4>
        ${s5.unlocked ? `<dl class="wz-sum">
          <div><dt>段数</dt><dd>${sm.segments}</dd></div><div><dt>成功 / 失败 / 中断</dt><dd>${sm.success} / ${sm.failed} / ${sm.interrupted}</dd></div><div><dt>待回传</dt><dd>${sm.upload}</dd></div>
          <div><dt>待补记</dt><dd>${sm.deferred}</dd></div><div><dt>待重采</dt><dd>${sm.redo}</dd></div></dl>
          <button type="button" class="btn btn--primary" data-act="ui" data-ui="wizard-finish" data-k="wz-go">去回传本批次</button>` : `<p class="help">完成前面各步后显示.</p>`}</div></li>
    </ol>
    <div class="modal__foot">${w.exited ? `<button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-close">完成, 留在采集页</button>` : `<button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-cancel" data-autofocus>取消</button>`}</div>
  </div></div>`;
}

export function renderOverlay(v, d) {
  if (v.calib) return renderCalib(v);
  if (v.wizard) return renderWizard(v);
  if (!d) return "";
  if (d.type === "confirm") return renderConfirm(d);
  if (d.type === "recheck") return renderRecheck(v);
  if (d.type === "wearer") return renderWearer(v, d);
  return "";
}
