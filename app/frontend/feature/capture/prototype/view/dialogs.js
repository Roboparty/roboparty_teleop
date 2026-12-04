import { attr, esc, icon, radioAttrs, spin } from "./markup.js";
import { renderChecklist } from "./checklist.js";
import { renderCalib } from "./calibration.js";

// 模态框外壳: 遮罩 + 标题 + 内容 + 底部按钮. dismissible 时点遮罩等同取消; 结束批次向导必须走完或点取消, 不响应遮罩点击.
// title / body / foot 均为已转义的 HTML.
// close: 右上角叉号按钮 (已转义的 HTML), 外观与展开预览的"收起预览"相同; 有叉号时标题与按钮放在同一标题栏. foot 为空时不渲染底部.
function modal({ title, body, foot = "", close = "", role = "dialog", wide = false, describedby = "", dismissible = true }) {
  const heading = `<h3 class="modal__title" id="dlg-title">${title}</h3>`;
  return `<div class="modal-backdrop"${dismissible ? ' data-act="ui" data-ui="dialog-cancel" data-self="1"' : ""}><div class="modal${wide ? " modal--wide" : ""}" role="${role}" aria-modal="true" aria-labelledby="dlg-title"${attr(describedby, "aria-describedby", describedby)}>
    ${close ? `<header class="modal__head">${heading}<span class="spacer"></span>${close}</header>` : heading}
    ${body}
    ${foot ? `<div class="modal__foot">${foot}</div>` : ""}</div></div>`;
}
const cancelBtn = (extra = "") => `<button type="button" class="btn btn--secondary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel"${extra}>取消</button>`;

function renderConfirm(d) {
  return modal({
    role: "alertdialog", describedby: "dlg-text", title: esc(d.title || "请确认"),
    body: `<p class="modal__text" id="dlg-text">${esc(d.text)}</p>`,
    foot: `${cancelBtn(" data-autofocus")}
    <button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-ok" data-k="dlg-ok">${esc(d.confirmLabel || "确认")}</button>`,
  });
}
function renderRecheck(v) {
  return modal({
    wide: true, title: "就绪检查 · 复查",
    body: `<p class="help" style="margin-bottom:12px">只读. 每段开始跟随前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿, 人工项不需要重做. 需要重做标定或换人时, 用单段采集流程右上角"更多"中的重新标定 / 更换穿戴者.</p>
    ${renderChecklist(v, { inDialog: true })}`,
    foot: `<button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-cancel" data-k="dlg-close" data-autofocus>关闭</button>`,
  });
}
function renderWearer(v, d) {
  return modal({
    title: "更换穿戴者",
    body: `<p class="modal__text">更换穿戴者后需重新${v.demo.device === "pico" ? "在头显内校准" : "标定"}, 并重新核对预览.</p>
    <p class="ios-list__head" id="dlg-wearer-k">新的穿戴者</p>
    <div class="ios-group ios-list" role="radiogroup" aria-labelledby="dlg-wearer-k">${v.wearers.map((w) => `<button type="button" class="ios-row ios-list__opt"${radioAttrs(w === d.value, w === d.value)} data-act="pick" data-field="dlg-wearer" data-value="${esc(w)}" data-k="dlg-wearer-${esc(w)}"${attr(w === d.value, "data-autofocus")}>
      <span>${esc(w)}</span>${w === v.lastWearer ? `<span class="ios-list__sub">当前</span>` : ""}<span class="ios-list__check" aria-hidden="true">${w === d.value ? icon("check") : ""}</span></button>`).join("")}</div>`,
    foot: `${cancelBtn()}
    <button type="button" class="btn btn--primary" data-act="ui" data-ui="wearer-ok" data-k="dlg-ok"${attr(d.value === v.lastWearer, "disabled")}>更换</button>`,
  });
}
function renderWizard(v) {
  const w = v.wizard;
  const st = (i) => {
    const done = [w.step1.pass, w.robotSupported, w.exited, w.boardClosed, false][i - 1];
    const unlocked = [true, w.step1.pass, w.step1.pass && w.robotSupported, w.exited, w.exited && w.boardClosed][i - 1];
    // 序号圈复用准备清单的 .cl-status: 完成为绿色实心勾, 当前为实心蓝 + 光圈, 锁定为橙色虚线描边.
    const tone = done ? "ok" : unlocked ? "active" : "warn";
    return { done, unlocked, cls: `${done ? "is-done" : unlocked ? "is-current" : "is-locked"} cl-tone--${tone}` };
  };
  const dot = (i, s) => `<span class="cl-status" aria-hidden="true">${s.done ? icon("check", "ico--sm") : i}</span>`;
  const s1 = st(1), s2 = st(2), s3 = st(3), s4 = st(4), s5 = st(5);
  const sm = w.summary;
  return modal({
    wide: true, dismissible: false, title: `结束批次 <span class="tag tag--seg">${esc(sm.batch)}</span>`,
    body: `<p class="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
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
    </ol>`,
    // 退出遥操前可取消 (右上角叉号, 同 Esc); 退出后不能再取消, 只能完成.
    close: w.exited ? "" : `<button type="button" class="head-btn" data-act="cmd" data-cmd="wizard_close" data-k="wz-cancel" aria-label="取消 (Esc)" title="取消 (Esc)" data-autofocus>${icon("close")}</button>`,
    foot: w.exited ? `<button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-close">完成, 留在采集页</button>` : "",
  });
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
