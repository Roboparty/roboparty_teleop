export const $ = (selector, root = document) => root.querySelector(selector);

const previousMarkup = new WeakMap();

// 区域内已滚动的元素 (如任务卡的 .panel__body): 记下从 root 出发的子节点下标路径与类名.
// innerHTML 替换会新建这些滚动容器, 滚动位置归零 — 点"更多", 选完成情况等任何重绘都会让内容跳回顶部.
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
    // 只恢复到同一种容器上 (结构变了, 如切换了任务卡, 就不恢复).
    if (!node || node.className !== s.cls) continue;
    node.scrollTop = s.top;
    node.scrollLeft = s.left;
  }
}

// 只在内容变化时替换, 并恢复焦点, 光标与滚动位置.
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

export function toast(text, tone, { dedupe = false } = {}) {
  const host = $("#cp-toasts");
  const cls = `toast${tone === "warn" ? " toast--warn" : ""}`;
  if (dedupe && [...host.children].some((el) => el.className === cls && el.textContent === text)) return;
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  host.append(el);
  setTimeout(() => el.remove(), 3600);
}
