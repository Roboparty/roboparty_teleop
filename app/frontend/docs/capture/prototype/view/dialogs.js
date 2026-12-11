import { attr, closeBtn, esc, icon, radioAttrs, spin } from "./markup.js";
import { renderChecklist } from "./checklist.js";
import { renderCalib } from "./calibration.js";

// 模态框外壳: 遮罩 + 标题 + 内容 + 底部按钮. dismissible 时点遮罩等同取消; 结束批次向导必须走完或点取消, 不响应遮罩点击.
// title / body / foot 均为已转义的 HTML.
// close: 右上角叉号按钮 (已转义的 HTML, 用 closeBtn 生成), 外观与展开预览的"收起预览"相同; 有叉号时标题与按钮放在同一标题栏.
// 所有弹窗同一种写法 (同结束批次): 取消 / 关闭只在右上角叉号 (同 Esc), 底部只放一个主按钮, 撑满内容宽度. foot 为空时不渲染底部.
function modal({ title, body, foot = "", close = "", role = "dialog", wide = false, describedby = "", dismissible = true }) {
  const heading = `<h3 class="modal__title" id="dlg-title">${title}</h3>`;
  return `<div class="modal-backdrop"${dismissible ? ' data-act="ui" data-ui="dialog-cancel" data-self="1"' : ""}><div class="modal${wide ? " modal--wide" : ""}" role="${role}" aria-modal="true" aria-labelledby="dlg-title"${attr(describedby, "aria-describedby", describedby)}>
    ${close ? `<header class="modal__head">${heading}<span class="spacer"></span>${close}</header>` : heading}
    ${body}
    ${foot ? `<div class="modal__foot">${foot}</div>` : ""}</div></div>`;
}
const dialogClose = (label, autofocus) => closeBtn('data-act="ui" data-ui="dialog-cancel" data-k="dlg-cancel"', { label, autofocus });

function renderConfirm(d) {
  return modal({
    role: "alertdialog", describedby: "dlg-text", title: esc(d.title || "请确认"), close: dialogClose(),
    body: `<p class="modal__text" id="dlg-text">${esc(d.text)}</p>`,
    foot: `<button type="button" class="btn btn--primary" data-act="ui" data-ui="dialog-ok" data-k="dlg-ok">${esc(d.confirmLabel || "确认")}</button>`,
  });
}
function renderRecheck(v) {
  return modal({
    wide: true, title: "就绪检查 · 复查", close: dialogClose("关闭"),
    body: `<p class="help" style="margin-bottom:12px">只读. 每段开始跟随前, 系统自动复核机器人链路, 输入设备, 发布许可与站姿, 人工项不需要重做. 需要重做标定或换人时, 用单段采集流程右上角"更多"中的重新标定 / 更换穿戴者.</p>
    ${renderChecklist(v, { inDialog: true })}`,
  });
}
function renderWearer(v, d) {
  return modal({
    title: "更换穿戴者", close: dialogClose("取消", false), // 选择类弹窗: 焦点留给当前选项
    body: `<p class="modal__text">更换穿戴者后需重新${v.demo.device === "pico" ? "在头显内校准" : "标定"}, 并重新核对预览.</p>
    <p class="ios-list__head" id="dlg-wearer-k">新的穿戴者</p>
    <div class="ios-group ios-list" role="radiogroup" aria-labelledby="dlg-wearer-k">${v.wearers.map((w) => `<button type="button" class="ios-row ios-list__opt"${radioAttrs(w === d.value, w === d.value)} data-act="pick" data-field="dlg-wearer" data-value="${esc(w)}" data-k="dlg-wearer-${esc(w)}"${attr(w === d.value, "data-autofocus")}>
      <span>${esc(w)}</span>${w === v.lastWearer ? `<span class="ios-list__sub">当前</span>` : ""}<span class="ios-list__check" aria-hidden="true">${w === d.value ? icon("check") : ""}</span></button>`).join("")}</div>`,
    foot: `<button type="button" class="btn btn--primary" data-act="ui" data-ui="wearer-ok" data-k="dlg-ok"${attr(d.value === v.lastWearer, "disabled")}>更换</button>`,
  });
}
function renderStartBoard(v, d) {
  const bs = v.boardServices || {};
  const requiresPassword = bs.requiresPassword ?? true;
  const robotUser = bs.robotUser || "robo";
  const robotHost = bs.robotHost || "192.168.137.250";
  const password = d.password ?? "robo";
  const ego = !!d.ego;
  const error = d.error || "";
  return modal({
    title: "启动板端服务",
    close: dialogClose("取消", false),
    body: `<form class="board-start-form" id="board-start-form" data-act="board-start-form">
      <p class="help" style="margin:0">启动前请确认机器人已物理支撑且周围无人。</p>
      <label class="board-start-form__field" for="dlg-board-host">
        <span class="board-start-form__label-row">
          <span>机器人 IP</span>
          <span class="board-start-form__meta">${esc(robotUser)}</span>
        </span>
        <input id="dlg-board-host" type="text" class="board-start-form__input board-start-form__input--readonly tnum" value="${esc(robotHost)}" readonly>
      </label>
      ${requiresPassword ? `<label class="board-start-form__field" for="dlg-board-password">
        <span>密码</span>
        <input id="dlg-board-password" type="password" class="board-start-form__input" autocomplete="off" spellcheck="false" data-input="board-password" data-k="dlg-board-password" data-autofocus value="${esc(password)}" placeholder="${esc(`输入 ${robotUser} 密码`)}">
      </label>` : ""}
      <label class="check board-start-form__check">
        <input type="checkbox" data-act="board-ego" data-k="dlg-board-ego"${attr(ego, "checked")}>
        <span>启用 EGO 双目相机</span>
      </label>
      ${ego ? `<p class="help" style="margin:0">使用 EGO 相机时请先拔下 USB，待机器人上电启动完成后再插回，然后启动采集。</p>` : ""}
      ${error ? `<p class="help" role="alert" style="color:var(--rp-err);margin:0">${esc(error)}</p>` : ""}
    </form>`,
    foot: `<button type="button" class="btn btn--primary" data-act="ui" data-ui="board-start-ok" data-k="dlg-ok"${attr(requiresPassword && !password, "disabled")}>启动板端服务</button>`,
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
  const bs = w.boardServices || null;
  const stoppingBoard = bs?.busyAction === "stop";
  const checkingBoard = bs?.busyAction === "check";
  const boardResult = bs?.lastResult;
  const stopUnconfirmed = boardResult?.action === "stop" && boardResult.status !== "succeeded";
  const boardStopped = bs?.state === "stopped" && !bs.busy && !stopUnconfirmed;
  const showBoardCheck = !boardStopped && (checkingBoard || !bs?.canStop || stopUnconfirmed || boardResult?.action === "check");
  const canDismiss = !w.exited && !w.exiting && !stoppingBoard;
  let step4Actions = "";
  if (bs && s4.unlocked) {
    if (stoppingBoard) {
      step4Actions = `<button type="button" class="btn btn--danger btn--sm is-busy" disabled>${spin}正在停止板端服务…</button>`;
    } else if (boardStopped) {
      step4Actions = `<span style="color:var(--rp-ok);font-size:13px">已确认 4 个板端 screen 会话均已退出</span>`;
    } else {
      const checkButton = showBoardCheck ? `<button type="button" class="btn btn--secondary btn--sm${checkingBoard ? " is-busy" : ""}" data-act="cmd" data-cmd="board_services_check" data-k="wz-board-check"${attr(bs.busy, "disabled")}>${checkingBoard ? spin : ""}重新检查板端会话</button>` : "";
      const stopButton = bs.canStop ? `<button type="button" class="btn btn--danger btn--sm" data-act="cmd" data-cmd="board_services_stop" data-k="wz-board-stop">停止板端服务</button>` : "";
      step4Actions = checkButton + stopButton;
    }
  }
  const step4Receipt = stopUnconfirmed
    ? `<p class="help" role="alert" style="color:${boardResult.status === "unknown" ? "var(--rp-warn)" : "var(--rp-err)"};margin:0 0 8px">${esc(boardResult.label)}: ${esc(boardResult.message)}${boardResult.logPath && !boardResult.message.includes(boardResult.logPath) ? ` (日志: ${esc(boardResult.logPath)})` : ""}</p>`
    : boardResult?.action === "check" && !boardStopped
      ? `<p class="help" role="status">${esc(boardResult.label)}: ${esc(boardResult.message)}</p>`
      : "";
  return modal({
    wide: true, dismissible: false, title: `${sm.trial ? "结束体验" : "结束批次"} <span class="tag tag--seg">${esc(sm.batch)}</span>`,
    body: `<p class="help">按固定顺序执行, 前一步未完成时后一步锁定. 退出顺序不能颠倒.</p>
    <ol class="wz">
      <li class="wz-step ${s1.cls}">${dot(1, s1)}<div><h4>核对录制 <span class="tag">自动</span></h4><p>${esc(w.step1.text)}</p>
        ${w.step1.wrapUp ? `<button type="button" class="btn btn--primary btn--sm" data-act="cmd" data-cmd="wrap_up" data-k="wz-wrap">一键收尾</button>` : ""}</div></li>
      <li class="wz-step ${s2.cls}">${dot(2, s2)}<div><h4>支撑机器人并失能 <span class="tag">人工</span></h4>
        <label class="check"><input type="checkbox" data-act="wizard" data-field="robotSupported" data-k="wz-2"${attr(w.robotSupported, "checked")}${attr(!s2.unlocked || w.exited, "disabled")}>已按实机流程支撑机器人, 并用板端手柄停止推理, 失能</label></div></li>
      <li class="wz-step ${s3.cls}">${dot(3, s3)}<div><h4>退出遥操 <span class="tag">自动执行</span></h4>
        <p class="help" style="margin-bottom:8px">退出遥操不会停止板端录制. 前置核对已保证没有进行中的录制.</p>
        ${w.exited ? `<p style="color:var(--rp-ok);margin:0">已退出遥操</p>` : `<button type="button" class="btn btn--primary btn--sm${w.exiting ? " is-busy" : ""}" data-act="cmd" data-cmd="exit_teleop" data-k="wz-exit"${attr(!s3.unlocked || w.exiting, "disabled")}>${w.exiting ? spin + "退出中…" : "退出遥操"}</button>`}</div></li>
      <li class="wz-step ${s4.cls}">${dot(4, s4)}<div><h4>板端关闭采集服务 <span class="tag">网页停止 / 人工</span></h4>
        ${step4Actions ? `<div class="wz-board-actions">${step4Actions}</div>` : ""}${step4Receipt}
        <label class="check"><input type="checkbox" data-act="wizard" data-field="boardClosed" data-k="wz-4"${attr(w.boardClosed, "checked")}${attr(!s4.unlocked || stoppingBoard, "disabled")}>板端已关闭遥操并退出采集服务</label></div></li>
      <li class="wz-step ${s5.cls}">${dot(5, s5)}<div><h4>本批次摘要</h4>
        ${s5.unlocked ? `<dl class="wz-sum">
          ${sm.task ? `<div><dt>任务</dt><dd>${esc(sm.task)}${sm.trial ? " (体验)" : ""}</dd></div>` : ""}<div><dt>段数</dt><dd>${sm.segments}</dd></div><div><dt>成功 / 失败 / 中断</dt><dd>${sm.success} / ${sm.failed} / ${sm.interrupted}</dd></div><div><dt>待回传</dt><dd>${sm.upload}</dd></div>
          <div><dt>待补记</dt><dd>${sm.deferred}</dd></div><div><dt>待重采</dt><dd>${sm.redo}</dd></div></dl>` : `<p class="help">完成前面各步后显示.</p>`}</div></li>
    </ol>`,
    // 退出遥操前可取消 (右上角叉号, 同 Esc); 退出遥操中, 停止板端服务中或退出后不能再取消.
    close: canDismiss ? closeBtn('data-act="cmd" data-cmd="wizard_close" data-k="wz-cancel"') : "",
    foot: w.exited ? `
      ${s5.unlocked ? `<button type="button" class="btn btn--primary" data-act="ui" data-ui="wizard-finish" data-k="wz-go"${attr(stoppingBoard, "disabled")}>去回传本批次</button>` : ""}
      <button type="button" class="btn btn--secondary" data-act="cmd" data-cmd="wizard_close" data-k="wz-close"${attr(stoppingBoard, "disabled")}>完成, 留在采集页</button>` : "",
  });
}

export function renderOverlay(v, d) {
  if (v.calib) return renderCalib(v);
  if (d && d.type === "confirm") return renderConfirm(d);
  if (d && d.type === "start-board") return renderStartBoard(v, d);
  if (v.wizard) return renderWizard(v);
  if (!d) return "";
  if (d.type === "recheck") return renderRecheck(v);
  if (d.type === "wearer") return renderWearer(v, d);
  return "";
}
