import { patch } from "../view/dom.js";
import { attr, esc } from "../view/markup.js";

export function mountDemoPanel(host, { backend, collapsed, onPreset }) {
  function render() {
    const d = backend.view().demo;
    host.dataset.collapsed = String(collapsed);
    const chk = (key, label, checked) => `<label><input type="checkbox" data-demo="${key}" data-k="demo-${key}"${attr(checked, "checked")}>${label}</label>`;
    const select = (key, label, value, opts) => `<label class="demo__field"><span>${label}</span><select class="input" style="height:28px" data-demo="${key}" data-k="demo-${key}" aria-label="${label}">${opts.map(([id, text]) => `<option value="${id}"${attr(value === id, "selected")}>${esc(text)}</option>`).join("")}</select></label>`;
    const html = collapsed ? `<button type="button" class="demo__toggle" data-demo-toggle aria-expanded="false" data-k="demo-toggle">▸ 原型演示</button>` : `
      <button type="button" class="demo__toggle" data-demo-toggle aria-expanded="true" data-k="demo-toggle">▾ 原型演示 <span class="muted" style="font-weight:400">(不属于设计)</span></button>
      <h5>场景</h5>
      <select class="input" style="height:30px" data-demo="preset" data-k="demo-preset" aria-label="载入场景">
        <option value="">载入场景…</option>${backend.presets.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("")}</select>
      <h5>采集设备</h5>
      <button type="button" class="btn btn--secondary" data-demo="press" data-k="demo-press">穿戴者按设备键: 下一步</button>
      <h5>服务与预览</h5>
      ${select("boardState", "板端会话", d.boardState, [["running", "4 会话运行中"], ["stopped", "未启动 (SSH 通)"], ["partial", "部分残留会话"], ["unknown", "SSH 不可达"]])}
      ${select("picoState", "PICO 服务", d.picoState, [["running", "运行中"], ["stopped", "未运行"], ["failed", "启动失败"], ["not_installed", "未安装"]])}
      ${select("previewState", "3D 预览", d.previewState, [["live", "实时画面"], ["loading", "加载中"], ["failed", "启动失败"], ["mock", "模拟未启动"]])}
      <h5>故障</h5>
      ${chk("robotLink", "机器人链路断开", !d.robotLink)}
      ${chk("inputFault", "输入中断 (右手)", d.inputFault)}
      ${chk("dj06", "DJ06 断连", !d.dj06)}
      ${chk("diskLow", "板端空间不足", d.diskLow)}
      <button type="button" class="btn btn--secondary" data-demo="orphan" data-k="demo-orphan">发现进行中的录制 (#7)</button>
      ${chk("orphanTakeover", "后端可接管", d.orphanTakeover)}
      <h5>外壳状态</h5>
      ${chk("readOnly", "只读观看 (另一窗口持有)", d.readOnly)}
      ${chk("backendDisconnected", "后端连接中断", d.backendDisconnected)}
      ${chk("mockMode", "模拟模式徽标", d.mockMode)}
      <h5>下一次</h5>
      ${chk("startTimeout", "开录超时 (结果未知)", d.startTimeout)}
      ${select("startResult", "超时后板端", d.startResult, [["recording", "已开始录制"], ["idle", "空闲, 未开录"], ["starting", "仍在开始中"]])}
      ${chk("calibFail", "标定失败", d.calibFail)}
      ${chk("boardStopFail", "停止板端服务失败", d.boardStopFail)}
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
      if (k === "press") backend.demo.devicePress().then((r) => r.error && backend.note(r.error, "warn"));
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
    if (k === "boardState") return backend.demo.boardState(t.value);
    if (k === "picoState") return backend.demo.picoState(t.value);
    if (k === "previewState") return backend.demo.previewState(t.value);
    if (k === "readOnly" || k === "backendDisconnected" || k === "mockMode") return backend.demo.shell(k, t.checked);
    if (k === "robotLink") return backend.demo.robotLink(!t.checked);
    if (k === "inputFault") return backend.demo.inputFault(t.checked);
    if (k === "dj06") return backend.demo.dj06(!t.checked);
    if (k === "diskLow") return backend.demo.diskLow(t.checked);
    if (k === "nextResult" || k === "startResult") return backend.demo.set(k, t.value);
    backend.demo.set(k, t.checked);
  }

  host.addEventListener("click", onDemo);
  host.addEventListener("change", onDemo);
  backend.subscribe(render);
  render();
}
