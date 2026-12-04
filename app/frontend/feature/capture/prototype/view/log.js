import { $, patch } from "./dom.js";
import { actionButton, esc, radioAttrs } from "./markup.js";

// ===================== 最近操作 =====================
const LOG_LEVEL = { info: "信息", ok: "成功", warn: "警告", error: "错误" };
function renderLog(v, logFilter) {
  const count = (lv) => v.log.filter((e) => e.level === lv).length;
  const nWarn = count("warn"), nErr = count("error"), nAttn = nWarn + nErr;
  const filter = logFilter === "attn" ? "attn" : "all";
  const rows = filter === "attn" ? v.log.filter((e) => e.level === "warn" || e.level === "error") : v.log;
  // 两项互斥: 与其他单选一样用 radiogroup + 方向键切换.
  const chip = (key, label) => `<button type="button" class="chip"${radioAttrs(filter === key, filter === key)} data-act="ui" data-ui="log-filter" data-filter="${key}" data-k="lg-${key}">${label}</button>`;
  const list = rows.length
    ? rows.map((e) => `<li class="lg-row lg-row--${esc(e.level)}"><time class="lg-t">${esc(e.time)}</time><span class="lg-lv">${LOG_LEVEL[e.level] || LOG_LEVEL.info}</span><span class="lg-who">${esc(e.who)}</span><span class="lg-text">${esc(e.text)}${e.actions.length ? `<span class="lg-acts">${e.actions.map((a) => actionButton(a)).join("")}</span>` : ""}</span></li>`).join("")
    : `<li class="lg-empty">${v.log.length ? "没有警告或错误" : "暂无操作"}</li>`;
  return `<header class="lg-head">
      <h3 class="lg-title" id="lg-title">最近操作</h3>
      <span class="lg-sum tnum">共 ${v.log.length} 条${nErr ? `<span class="lg-sum__n lg-sum__n--error">${nErr} 错误</span>` : ""}${nWarn ? `<span class="lg-sum__n lg-sum__n--warn">${nWarn} 警告</span>` : ""}</span>
      <div class="lg-filter" role="radiogroup" aria-label="筛选">${chip("all", "全部")}${chip("attn", `警告与错误${nAttn ? ` ${nAttn}` : ""}`)}</div>
    </header>
    <ol class="lg-list" role="log" aria-labelledby="lg-title" tabindex="0">${list}</ol>`;
}

const LOG_VISIBLE = 3;

export function mountLog(host) {
  host.addEventListener("scroll", (ev) => {
    if (ev.target.matches(".lg-list")) syncFade(ev.target);
  }, true);
  window.addEventListener("resize", () => syncLog($(".lg-list", host)));

  return function updateLog(view, filter) {
    const top = $(".lg-list", host)?.scrollTop ?? 0;
    const changed = patch(host, renderLog(view, filter));
    const list = $(".lg-list", host);
    if (changed && top) list.scrollTop = top;
    syncLog(list);
  };
}

function syncLog(list) {
  if (!list) return;
  // 按前 3 行的实际高度限制列表，正文换行时也能完整显示。
  const rows = [...list.children].slice(0, LOG_VISIBLE);
  const height = rows.reduce((sum, row) => sum + row.offsetHeight, 0);
  const maxHeight = height ? `${height}px` : "";
  if (list.style.maxHeight !== maxHeight) list.style.maxHeight = maxHeight;
  syncFade(list);
}

function syncFade(list) {
  const more = list.scrollHeight - list.clientHeight - list.scrollTop > 1;
  list.classList.toggle("is-more", more);
  list.classList.toggle("is-scrolled", list.scrollTop > 1);
}
