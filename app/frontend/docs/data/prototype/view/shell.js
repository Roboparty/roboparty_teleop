// 外壳级片段: 顶部状态栏 (只读观看 + 接管操作, 模拟模式徽标) 与底部轻提示.
import { esc, icon } from "./dom.js";

export function headerStatus(v) {
  const parts = [];
  if (v.read_only) {
    parts.push(`<span class="operator-pill" role="status" title="只读观看 (另一窗口持有操作权)">只读观看<span class="operator-pill__detail"> (另一窗口持有操作权)</span>
        <button type="button" class="operator-btn" data-act="claim" data-k="claim">接管操作</button></span>`);
  }
  if (v.mock_mode) parts.push(`<span class="mock-badge" title="当前以模拟适配器运行, 不连接实机机器人">模拟模式</span>`);
  return parts.join("");
}

const TOAST_ICON = { ok: "okCircle", info: "info" };

export function toastHtml(t) {
  if (!t) return "";
  return `<div class="toast is-${t.level}" role="${t.level === "error" ? "alert" : "status"}">${icon(TOAST_ICON[t.level] || "alert", "ico--sm")}<span>${esc(t.text)}</span></div>`;
}
