import { attr, closeBtn, esc, icon, spin } from "./markup.js";

const POSE_IMG = (name) => `../../../../../rp_teleop/docs/assets/pnlink_sop/${name}.webp`;
function poseFigure(name, title, caption) {
  return `<figure class="calib__pose"><img src="${POSE_IMG(name)}" alt="${esc(title)} 示意" onerror="this.style.visibility='hidden'"><figcaption>${esc(caption)}</figcaption></figure>`;
}
export function renderCalib(v) {
  const c = v.calib;
  const names = ["就位", "倒计时", "采集", "等待结果", "完成"];
  const steps = names.map((n, i) => {
    const k = i + 1;
    const cls = k < c.stage || (k === 5 && c.stage === 5 && !c.failed) ? "is-done" : k === c.stage ? "is-current" : "";
    return `<li class="${cls}"${attr(k === c.stage, "aria-current", "step")}>${"①②③④⑤"[i]} ${n}</li>`;
  }).join("");
  let body = "";
  if (c.stage === 1) {
    body = `<div class="calib__panel"><h3>就位</h3><p>传感器和手套已固定, 站到标定位置. 页面已先让目标复原 (标定只在复原状态接受).</p>
      <label class="check" style="margin-bottom:20px"><input type="checkbox" data-act="calib-ready" data-k="cal-ready"${attr(c.ready, "checked")} data-autofocus>传感器和手套已固定, 已站到标定位置</label>
      <div><button type="button" class="btn btn--primary" data-act="cmd" data-cmd="calib_start" data-k="cal-start"${attr(!c.ready, "disabled")}>开始</button></div></div>
      ${poseFigure("v_pose", "V-Pose", "接下来先摆 V-Pose: 双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°")}`;
  } else if (c.stage === 2) {
    body = `<div class="calib__panel" aria-live="polite"><span class="calib__pose-name">V-Pose</span><div class="calib__count">${c.countdown}</div>
      <h3>摆好 V-Pose, 保持稳定</h3><p>倒计时结束后出现进度, 再开始转向 B-Pose. 不要提前.</p></div>
      ${poseFigure("v_pose", "V-Pose", "双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°")}`;
  } else if (c.stage === 3) {
    const C = 2 * Math.PI * 68;
    body = `<div class="calib__panel"><span class="calib__pose-name">B-Pose</span>
      <svg class="ring" viewBox="0 0 160 160" role="progressbar" aria-label="采集进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${c.progress}"><circle class="bg" cx="80" cy="80" r="68"/><circle class="fg" cx="80" cy="80" r="68" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - c.progress / 100)}"/><text x="80" y="92" text-anchor="middle">${c.progress}%</text></svg>
      <h3>缓慢, 连续地转到 B-Pose</h3><p>保持双手并拢, 拇指与四指约 45°. 不要提前完成.</p></div>
      ${poseFigure("b_pose", "B-Pose", "保持双手并拢, 拇指与四指约 45°, 到达图中姿势")}`;
  } else if (c.stage === 4) {
    body = `<div class="calib__panel" role="status"><div class="calib__result" style="color:var(--rp-primary)">${spin}<h3 style="margin:0">请保持不动, 等待设备结果</h3></div><p style="margin-top:12px">进度已到 100%, 设备返回最终结果前不代表成功.</p></div>`;
  } else if (c.failed) {
    body = `<div class="calib__panel" role="alert"><div class="calib__result calib__result--err">${icon("error", "ico--lg")}<h3 style="margin:0">标定失败</h3></div>
      <p style="margin-top:12px">${esc(c.failed)}</p><div class="cl-actions"><button type="button" class="btn btn--primary" data-act="cmd" data-cmd="calib_retry" data-k="cal-retry" data-autofocus>重试</button></div></div>`;
  } else {
    body = `<div class="calib__panel" role="status"><div class="calib__result calib__result--ok">${icon("check", "ico--lg")}<h3 style="margin:0">标定完成</h3></div>
      <p style="margin-top:12px">请返回准备清单核对实时预览.</p>
      <div class="cl-actions"><button type="button" class="btn btn--primary" data-act="cmd" data-cmd="calib_close" data-k="cal-done" data-autofocus>返回准备清单</button></div></div>`;
  }
  // 取消 / 返回在右上角叉号 (与其他弹窗相同). 标定进行中 (倒计时, 采集, 等待结果) Esc 不生效, 只能点叉号, 提示写明本次作废.
  const running = c.stage > 1 && c.stage < 5;
  const close = closeBtn('data-act="cmd" data-cmd="calib_close" data-k="cal-close"', {
    label: c.stage === 5 && !c.failed ? "返回准备清单" : running ? "取消标定, 本次标定作废" : "取消标定",
    esc: !running, autofocus: false,
  });
  return `<div class="calib" role="dialog" aria-modal="true" aria-labelledby="cal-title">
    <header class="calib__head"><h2 class="calib__title" id="cal-title">PN-Link 标定</h2><ol class="calib__steps" aria-label="标定步骤">${steps}</ol>${close}</header>
    <div class="calib__body">${body}</div>
    <footer class="calib__foot"><span class="help">设备要求其他动作 (T-Pose, A-Pose 等) 时, 以设备返回的动作名为准. 标定成功后不要提前跟随.</span></footer>
  </div>`;
}
