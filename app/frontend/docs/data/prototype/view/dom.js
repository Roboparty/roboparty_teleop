export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const previousMarkup = new WeakMap();

// 区域内已滚动的元素: 记下从 root 出发的子节点下标路径与类名, innerHTML 替换后恢复滚动位置.
function saveScroll(root) {
  const out = [];
  const walk = (node, path) => {
    if (node.scrollTop || node.scrollLeft) out.push({ path, cls: node.className, top: node.scrollTop, left: node.scrollLeft });
    [...node.children].forEach((c, i) => walk(c, [...path, i]));
  };
  [...root.children].forEach((c, i) => walk(c, [i]));
  return out;
}
function restoreScroll(root, saved) {
  for (const s of saved) {
    let node = root;
    for (const i of s.path) node = node?.children[i];
    if (!node || node.className !== s.cls) continue;
    node.scrollTop = s.top;
    node.scrollLeft = s.left;
  }
}

/** 只在内容变化时替换, 并恢复焦点 (按 data-k), 光标与滚动位置. */
export function patch(el, html) {
  if (previousMarkup.get(el) === html) return false;
  previousMarkup.set(el, html);
  const active = document.activeElement;
  const key = active && el.contains(active) ? active.getAttribute("data-k") : null;
  const sel = key && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
  const scroll = saveScroll(el);
  el.innerHTML = html;
  restoreScroll(el, scroll);
  if (key) {
    const next = el.querySelector(`[data-k="${CSS.escape(key)}"]`);
    if (next && !next.disabled) {
      next.focus({ preventScroll: true });
      if (sel && "setSelectionRange" in next) try { next.setSelectionRange(sel[0], sel[1]); } catch (_) { /* number 输入不支持 */ }
    }
  }
  return true;
}

/** 按 key 复用子元素的列表更新: 每行独立比较, 进度刷新时不重建整张表 (保留悬停, 焦点与打开的菜单). */
export function patchKeyed(container, items) {
  const existing = new Map([...container.children].map((el) => [el.dataset.key, el]));
  let prev = null;
  for (const { key, html } of items) {
    let el = existing.get(key);
    if (el) existing.delete(key);
    else {
      el = document.createElement("div");
      el.className = "dp-rw";
      el.dataset.key = key;
    }
    patch(el, html);
    const want = prev ? prev.nextSibling : container.firstChild;
    if (want !== el) container.insertBefore(el, want);
    prev = el;
  }
  for (const el of existing.values()) el.remove();
}

export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const attr = (cond, name, value = "") => (cond ? ` ${name}${value !== "" ? `="${esc(value)}"` : ""}` : "");

// 线性图标 (24 px 网格, Lucide 风格, ISC 许可).
export const ICON = {
  check: '<path d="M20 6 9 17l-5-5"/>',
  copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  more: '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>',
  close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  chevronRight: '<path d="m9 18 6-6-6-6"/>',
  back: '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
  search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  download: '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  error: '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
  okCircle: '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
  laptop: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
  robot: '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>',
  play: '<path d="M6 4.5v15a1 1 0 0 0 1.52.85l12-7.5a1 1 0 0 0 0-1.7l-12-7.5A1 1 0 0 0 6 4.5z"/>',
  pause: '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>',
  flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>',
  history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  stethoscope: '<path d="M11 2v2"/><path d="M5 2v2"/><path d="M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1"/><path d="M8 15a6 6 0 0 0 12 0v-3"/><circle cx="20" cy="10" r="2"/>',
  corner: '<path d="M4 4v7a4 4 0 0 0 4 4h12"/>',
  activity: '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
  film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
  chevrons: '<path d="m7 15 5 5 5-5"/><path d="m7 9 5-5 5 5"/>',
  timeline: '<path d="M3 12h4"/><path d="M17 12h4"/><circle cx="12" cy="12" r="4"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
  clipboard: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
  layers: '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
  external: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
};
export const icon = (name, cls = "") => `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICON[name]}</svg>`;
export const spin = '<span class="spin" aria-hidden="true"></span>';

/** 状态标签: 文字 + 色调 (颜色只辅助识别). tone: ok | warn | err | primary | neutral. */
export const tag = (text, tone = "neutral", extra = "") => `<span class="tag${tone && tone !== "neutral" ? ` tag--${tone}` : ""}"${extra}>${esc(text)}</span>`;

/** 右上角关闭叉号: 30 px 圆形标题栏按钮 (同采集页 .head-btn). */
export const closeBtn = (act, label = "关闭", k = "close") => `<button type="button" class="head-btn" aria-label="${esc(label)}" title="${esc(label)} (Esc)" ${act} data-k="${esc(k)}">${icon("close")}</button>`;

/** 定宽计数徽标: 超过 99 显示 "99+", 完整数值放在 title 与读屏文字里. 宽度固定, 数字位数变化不挪动相邻控件.
 *  tone: "" (中性灰) | "primary" (品牌蓝实底, 同采集页待办计数) | "warn" (警告实底). */
export function countBadge(n, tone = "") {
  const cls = `dp-num tnum${tone ? ` dp-num--${tone}` : ""}`;
  if (n <= 99) return `<span class="${cls}">${n}</span>`;
  return `<span class="${cls}" title="${n}"><span aria-hidden="true">99+</span><span class="sr-only">${n}</span></span>`;
}
