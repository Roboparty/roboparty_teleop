// 质检工作区左侧: 离线回放视图. 回放生成 / 打开 / 失败等状态页, 以及 Rerun Web 查看器的原型示意
// (正式环境为同源嵌入的 iframe, 替换本文件中的 viewerMock 即可).
import { fmtElapsed } from "../mock/format.js";
import { esc, icon, spin } from "./dom.js";

const W = 1000;
const H = 220;
const TABS = [["joints", "关节曲线"], ["hands", "双手命令"], ["quality", "Quality"]];

const stage = (body, { err = false, alert = false } = {}) => `<div class="qc-stage${err ? " is-err" : ""}" role="${err || alert ? "alert" : "status"}">${body}</div>`;
const btn = (act, k, label, cls = "btn--primary", extra = "") => `<button type="button" class="btn ${cls} btn--sm" data-act="${act}" data-k="${k}"${extra}>${label}</button>`;

/** 回放状态页; 查看器就绪时返回 null. 打开请求失败 (前端) 覆盖后端的 opening. */
function stagePage(q, openError) {
  const r = openError && q.replay.state === "opening" ? { state: "open_failed", message: openError.problem } : q.replay;
  switch (r.state) {
    case "building": {
      const pct = Math.round((r.progress || 0) * 100);
      return stage(`${spin}<p><b>${esc(r.stageText)}</b></p>
        <span class="dp-job__bar qc-stage__bar"><i style="width:${pct}%"></i></span>
        <p class="help">本机尚无该段的离线回放缓存, 已自动生成 (replay_recording.sh --save-only). 完成后自动加载查看器; 离开工作区不会中断生成.</p>
        ${btn("action", "qc-cancel-build", "取消生成", "btn--secondary", ` data-action="cancel_job" data-id="${esc(q.session_id)}"`)}`);
    }
    case "permission_required": return stage(`${icon("info", "ico--xl")}<p>${esc(r.message)}</p>${btn("claim", "qc-claim", "接管操作并生成回放")}`);
    case "open_failed": return stage(`<p>${esc(r.message)}</p>${btn("qc-reopen", "qc-open-retry", "重试打开回放")}`, { err: true });
    case "opening": return stage(`${spin}<p>正在打开离线回放…</p>`);
    case "env_missing":
      return stage(`${icon("error", "ico--xl")}<p><b>离线回放环境未准备.</b> 本机缺少回放环境 (.venv-replay), 无法生成回放缓存或启动查看器.</p>
        <p class="help">请到设置页执行"准备回放环境" (离线时需预装依赖), 完成后回到此页重试.</p>
        <div class="qc-stage__acts">${btn("diag", "qc-env", "前往设置准备回放环境", "btn--primary", ' data-diag="replay_env"')}${btn("qc-reopen", "qc-retry", "重试", "btn--secondary")}</div>`, { err: true });
    case "exited":
    case "failed":
      return stage(`${icon("error", "ico--xl")}<p><b>${r.state === "exited" ? "回放进程已退出." : `回放缓存生成失败: ${esc(r.message)}`}</b></p>${btn("qc-reopen", "qc-retry", "重新加载回放")}`, { err: true });
    case "no_raw":
    case "legacy":
      return stage(`${icon("info", "ico--xl")}<p><b>${esc(r.message)}</b></p>${btn("qc-back", "qc-back2", "返回数据列表", "btn--secondary")}`, { alert: true });
    default: return null;
  }
}

// ---------- Rerun Web 查看器的原型示意 ----------
function wave(seed, t) {
  const a = (seed % 7) / 7;
  return Math.sin(t * 0.55 + a * 3) * 0.55 + Math.sin(t * 1.3 + a * 5) * 0.25 + Math.sin(t * 0.17 + a) * 0.2;
}
function curvePath(seed, dur, lag, gain, noise = 0) {
  const pts = [];
  const n = 140;
  for (let i = 0; i <= n; i++) {
    const t = (i / n) * dur;
    const y = wave(seed, t - lag) * gain + (noise ? Math.sin(i * 2.7) * noise : 0);
    pts.push(`${((i / n) * W).toFixed(1)},${(H / 2 - y * (H / 2.6)).toFixed(1)}`);
  }
  return `M${pts.join("L")}`;
}

function plot(v, qs, dur, cursor) {
  const x = (t) => ((t / dur) * W).toFixed(1);
  const seed = [...v.seed].reduce((a, c) => a + c.charCodeAt(0), 0);
  const tab = qs.viewTab || "joints";
  const curves = tab === "quality"
    ? `<path class="qc-plot__q" d="M0,40 L${x(dur * 0.31)},40 L${x(dur * 0.31)},180 L${x(dur * 0.34)},180 L${x(dur * 0.34)},40 L${W},40"/>
       <text class="qc-plot__note" x="12" y="${H - 12}">数据质量 (1 = 新鲜, 0 = 超过新鲜度阈值): 在此页签目检"质量为 0"的时段</text>`
    : `<path class="qc-plot__ref" d="${curvePath(seed, dur, 0, 1)}"/>
       <path class="qc-plot__wbc" d="${curvePath(seed, dur, 0.12, 0.96)}"/>
       <path class="qc-plot__act" d="${curvePath(seed, dur, 0.24, 0.92, tab === "hands" ? 0.04 : 0.015)}"/>`;
  const marks = v.marks.map((m) => `<g class="qc-plot__mark${qs.highlight === m.elapsed_s ? " is-hl" : ""}">
      <line x1="${x(m.elapsed_s)}" x2="${x(m.elapsed_s)}" y1="0" y2="${H}"/><text x="${+x(m.elapsed_s) + 6}" y="16">${esc(m.at)} ${esc(m.tag)}</text></g>`).join("");
  return `<svg class="qc-plot" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="三路关节曲线示意">
      <g class="qc-plot__grid">${[0.25, 0.5, 0.75].map((f) => `<line x1="0" x2="${W}" y1="${H * f}" y2="${H * f}"/>`).join("")}</g>
      ${curves}${marks}
      <line class="qc-plot__cursor" x1="${x(cursor)}" x2="${x(cursor)}" y1="0" y2="${H}"/>
    </svg>`;
}

function viewerMock(q, qs) {
  const v = q.viewer;
  const dur = Math.max(1, v.duration);
  const cursor = Math.min(qs.cursor, dur);
  const tab = qs.viewTab || "joints";
  const frame = Math.round(cursor * 30);
  const tabs = TABS.map(([id, label]) => `<button type="button" role="tab" aria-selected="${tab === id}" class="${tab === id ? "is-on" : ""}" data-act="qc-tab" data-tab="${id}" data-k="rr-${id}">${label}</button>`).join("");
  const video = v.ego ? `<div class="qc-video">${v.videoFrames.map((f) => `<div class="qc-video__eye"><span>${esc(f.label)}</span><span class="tnum">帧 ${Math.min(frame, f.frames)} / ${f.frames}</span></div>`).join("")}</div>` : "";
  const ticks = v.marks.map((m) => `<span class="rr__tick" style="left:${(m.elapsed_s / dur) * 100}%" title="${esc(`${m.at} ${m.tag}`)}"></span>`).join("");
  return `<div class="rr" aria-label="离线回放视图">
    <div class="rr__bar"><span class="rr__brand">Rerun</span>
      <div class="rr__tabs" role="tablist">${tabs}</div>
      <span class="spacer"></span>
      <span class="rr__legend"><i class="ref"></i>reference<i class="wbc"></i>wbc<i class="act"></i>actual</span></div>
    ${plot(v, qs, dur, cursor)}
    ${video}
    <div class="rr__time">
      <button type="button" class="icon-btn icon-btn--dark" data-act="qc-play" aria-label="${qs.playing ? "暂停" : "播放"}" data-k="rr-play">${icon(qs.playing ? "pause" : "play", "ico--sm")}</button>
      <div class="rr__track">
        <input type="range" min="0" max="${dur.toFixed(1)}" step="0.1" value="${cursor.toFixed(1)}" data-act="qc-seek" aria-label="时间轴" data-k="rr-seek">
        ${ticks}
      </div>
      <span class="tnum rr__clock">${esc(fmtElapsed(cursor))} / ${esc(fmtElapsed(dur))}</span>
    </div>
    <p class="rr__note">原型以静态示意代替 Rerun Web 查看器; 正式环境为同源嵌入的 iframe (/replay/&lt;viewer_id&gt;/viewer/). 时间轴上的红色刻度来自采集页的现场异常标记.</p>
  </div>`;
}

export function renderViewer(q, ui) {
  return stagePage(q, ui.qc?.openError) ?? viewerMock(q, ui.qc);
}
