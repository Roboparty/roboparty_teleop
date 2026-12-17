import { attr, esc, patch } from "../view/dom.js";

// 原型演示面板: 切换场景, 模拟外部条件 (板端在线, 采集页录制, 只读端, 空间, 故障注入). 不属于数据页设计.
export function mountDemoPanel(host, { backend, collapsed, onPreset }) {
  function render() {
    const d = backend.demo.get();
    host.dataset.collapsed = String(collapsed);
    const chk = (key, label, checked, title = "") => `<label${attr(title, "title", title)}><input type="checkbox" data-demo="${key}" data-k="demo-${key}"${attr(checked, "checked")}>${label}</label>`;
    const live = d.live;
    const html = collapsed ? `<button type="button" class="demo__toggle" data-demo-toggle aria-expanded="false" data-k="demo-toggle">▸ 原型演示</button>` : `
      <button type="button" class="demo__toggle" data-demo-toggle aria-expanded="true" data-k="demo-toggle">▾ 原型演示 <span class="muted" style="font-weight:400">(不属于设计)</span></button>
      <h5>场景</h5>
      <select class="input input--sm" data-demo="preset" data-k="demo-preset" aria-label="载入场景">
        <option value="">载入场景…</option>${backend.presets.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("")}</select>
      <h5>外部条件</h5>
      ${chk("robotOnline", "板端在线 (SSH 可达)", d.robotOnline)}
      ${chk("readOnly", "只读观看 (另一窗口持有)", d.readOnly)}
      ${chk("lowSpace", "存储空间偏低", d.lowSpace)}
      ${chk("mockMode", "模拟模式徽标", d.mockMode)}
      <h5>采集页录制 (<span>${{ idle: "空闲", recording: "录制中", saving: "保存中" }[live]}</span>)</h5>
      <div class="demo__row">
        <button type="button" class="btn btn--secondary" data-demo="startRecording" data-k="demo-rec"${attr(live !== "idle", "disabled")}>开始录制</button>
        <button type="button" class="btn btn--secondary" data-demo="stopRecording" data-k="demo-stop"${attr(live !== "recording", "disabled")}>停止并保存</button>
      </div>
      <button type="button" class="btn btn--secondary" data-demo="acceptLatest" data-k="demo-accept">采集页段验收: 成功</button>
      <h5>故障注入 (下一次)</h5>
      ${chk("failNextTransfer", "回传在 40% 处失败", d.failNextTransfer)}
      ${chk("dataChangedNext", "清理执行时文件已变化", d.dataChangedNext)}
      ${chk("replayEnvMissing", "缺少回放环境 (.venv-replay)", d.replayEnvMissing)}
      ${chk("viewerExited", "回放查看器异常退出", d.viewerExited)}
      ${chk("seekSupported", "查看器支持按时刻跳转", d.seekSupported, "Rerun Web 查看器 URL 参数跳转能力待真机验证; 关闭时演示回退方案")}
      <button type="button" class="btn btn--secondary" data-demo="restartBackend" data-k="demo-restart">后端重启 (进行中任务转为中断)</button>
      <p class="demo__note">时长已压缩: 回传约 140 MB/s, 生成回放约 3.5 s, 平滑约 3 s. 键盘: ↑ / ↓ 切换行, Enter 打开详情, Esc 逐层关闭, / 聚焦搜索.</p>`;
    patch(host, html);
  }
  function onDemo(ev) {
    ev.stopPropagation(); // 演示面板的操作由面板自己处理
    const t = ev.target.closest("[data-demo], [data-demo-toggle]");
    if (!t) return;
    if (t.hasAttribute("data-demo-toggle")) { collapsed = !collapsed; render(); return; }
    const k = t.dataset.demo;
    if (ev.type === "click" && t.tagName === "BUTTON") {
      if (k === "acceptLatest" && !backend.demo.acceptLatest()) t.title = "没有待验收的已保存录制";
      else backend.demo[k]?.();
      return;
    }
    if (ev.type === "change") {
      if (k === "preset") { if (t.value) onPreset(t.value); t.value = ""; return; }
      backend.demo.set(k, t.checked);
    }
  }
  host.addEventListener("click", onDemo);
  host.addEventListener("change", onDemo);
  host.addEventListener("keydown", (ev) => ev.stopPropagation());
  backend.subscribe(render);
  render();
}
