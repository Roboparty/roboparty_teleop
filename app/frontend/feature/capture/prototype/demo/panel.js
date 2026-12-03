import { patch, toast } from "../view/dom.js";
import { attr, esc } from "../view/markup.js";

export function mountDemoPanel(host, { backend, collapsed, onPreset }) {
  function render() {
    const d = backend.view().demo;
    host.dataset.collapsed = String(collapsed);
    const chk = (key, label, checked) => `<label><input type="checkbox" data-demo="${key}" data-k="demo-${key}"${attr(checked, "checked")}>${label}</label>`;
    const html = collapsed ? `<button type="button" class="demo__toggle" data-demo-toggle aria-expanded="false" data-k="demo-toggle">▸ 原型演示</button>` : `
      <button type="button" class="demo__toggle" data-demo-toggle aria-expanded="true" data-k="demo-toggle">▾ 原型演示 <span class="muted" style="font-weight:400">(不属于设计)</span></button>
      <h5>场景</h5>
      <select class="input" style="height:30px" data-demo="preset" data-k="demo-preset" aria-label="载入场景">
        <option value="">载入场景…</option>${backend.presets.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("")}</select>
      <h5>采集设备</h5>
      <button type="button" class="btn btn--secondary" data-demo="press" data-k="demo-press">穿戴者按设备键: 下一拍</button>
      <h5>故障</h5>
      ${chk("robotLink", "机器人链路断开", !d.robotLink)}
      ${chk("inputFault", "输入中断 (右手)", d.inputFault)}
      ${chk("dj06", "DJ06 断连", !d.dj06)}
      ${chk("diskLow", "板端空间不足", d.diskLow)}
      <button type="button" class="btn btn--secondary" data-demo="orphan" data-k="demo-orphan">发现进行中的录制 (#7)</button>
      ${chk("orphanTakeover", "后端可接管", d.orphanTakeover)}
      <h5>下一次</h5>
      ${chk("startTimeout", "开录超时 (结果未知)", d.startTimeout)}
      ${chk("calibFail", "标定失败", d.calibFail)}
      <div>保存结果:</div>
      <div class="demo__row">${[["saved", "已保存"], ["incomplete", "不完整"], ["missing", "缺话题"]].map(([id, l]) => `<label><input type="radio" name="demo-result" data-demo="nextResult" value="${id}" data-k="demo-r-${id}"${attr(d.nextResult === id, "checked")}>${l}</label>`).join("")}</div>
      <p class="demo__note">时长已压缩: 45 秒超时按 5 秒演示, 标定倒计时 2 倍速. 快捷键 B / A / X / S / E / C 可用.</p>`;
    patch(host, html);
  }
  function onDemo(ev) {
    ev.stopPropagation(); // 演示面板的操作由面板自己处理。
    const t = ev.target.closest("[data-demo], [data-demo-toggle]");
    if (!t) return;
    if (t.hasAttribute("data-demo-toggle")) { collapsed = !collapsed; render(); return; }
    const k = t.dataset.demo;
    if (ev.type === "click" && t.tagName === "BUTTON") {
      if (k === "press") backend.demo.devicePress().then((r) => r.error && toast(r.error, "warn"));
      if (k === "orphan") backend.demo.orphan();
      return;
    }
    if (ev.type !== "change") return;
    if (k === "preset") {
      if (!t.value) return;
      onPreset(t.value);
      t.value = "";
      return;
    }
    if (k === "robotLink") return backend.demo.robotLink(!t.checked);
    if (k === "inputFault") return backend.demo.inputFault(t.checked);
    if (k === "dj06") return backend.demo.dj06(!t.checked);
    if (k === "diskLow") return backend.demo.diskLow(t.checked);
    if (k === "nextResult") return backend.demo.set("nextResult", t.value);
    backend.demo.set(k, t.checked);
  }

  host.addEventListener("click", onDemo);
  host.addEventListener("change", onDemo);
  backend.subscribe(render);
  render();
}
