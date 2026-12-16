// Left side of the QC workspace: replay state pages, the same-origin Rerun Web viewer iframe, and
// in mock mode a static sketch of the viewer (no Rerun process runs without a replay environment).
import React from "react";
import { cx } from "../../shared/lib/cx";
import type { Qc, ReplayView } from "./api";
import { fmtElapsed } from "./format";
import { Ico, Spin } from "./ui";

const W = 1000;
const H = 220;
const TABS: [string, string][] = [["joints", "关节曲线"], ["hands", "双手命令"], ["quality", "Quality"]];

export interface ViewerUi {
  cursor: number;
  playing: boolean;
  tab: string;
  highlight: number | null;
}

function Stage({ err = false, alert = false, children }: { err?: boolean; alert?: boolean; children: React.ReactNode }) {
  return <div className={cx("qc-stage", err && "is-err")} role={err || alert ? "alert" : "status"}>{children}</div>;
}

export function StagePage({ replay, openError, opening, onReopen, onClaim, onCancelBuild, onBack, onSettings }: {
  replay: ReplayView;
  openError: string | null;
  opening: boolean;
  onReopen: () => void;
  onClaim: () => void;
  onCancelBuild: () => void;
  onBack: () => void;
  onSettings: () => void;
}): React.ReactElement | null {
  const state = openError && replay.state === "opening" ? "open_failed" : replay.state;
  switch (state) {
    case "building": {
      const pct = Math.round((replay.progress || 0) * 100);
      return (
        <Stage>
          <Spin />
          <p><b>{replay.stage_text || "正在生成离线回放缓存"}</b></p>
          <span className="dp-job__bar qc-stage__bar"><i style={{ width: `${pct}%` }} /></span>
          <p className="help">本机尚无该段的有效离线回放缓存, 已自动生成 (replay_recording.sh --save-only). 完成后自动加载查看器; 离开工作区不会中断生成.</p>
          <button type="button" className="btn btn--secondary btn--sm" onClick={onCancelBuild}>取消生成</button>
        </Stage>
      );
    }
    case "permission_required":
      return <Stage><Ico name="info" className="ico--xl" /><p>{replay.message}</p><button type="button" className="btn btn--primary btn--sm" onClick={onClaim}>接管操作并生成回放</button></Stage>;
    case "open_failed":
      return <Stage err><p>{openError}</p><button type="button" className="btn btn--primary btn--sm" disabled={opening} onClick={onReopen}>重试打开回放</button></Stage>;
    case "opening":
      return <Stage><Spin /><p>正在打开离线回放…</p></Stage>;
    case "env_missing":
      return (
        <Stage err>
          <Ico name="error" className="ico--xl" />
          <p><b>离线回放环境未准备.</b> 本机缺少回放环境 (.venv-replay), 无法生成回放缓存或启动查看器.</p>
          <p className="help">请到设置页执行"准备回放环境" (离线时需预装依赖), 完成后回到此页重试.</p>
          <div className="qc-stage__acts">
            <button type="button" className="btn btn--primary btn--sm" onClick={onSettings}>前往设置准备回放环境</button>
            <button type="button" className="btn btn--secondary btn--sm" onClick={onReopen}>重试</button>
          </div>
        </Stage>
      );
    case "exited":
    case "failed":
      return (
        <Stage err>
          <Ico name="error" className="ico--xl" />
          <p><b>{state === "exited" ? "回放进程已退出." : `回放缓存生成失败: ${replay.message ?? ""}`}</b></p>
          <button type="button" className="btn btn--primary btn--sm" onClick={onReopen}>重新加载回放</button>
        </Stage>
      );
    case "no_raw":
    case "legacy":
      return (
        <Stage alert>
          <Ico name="info" className="ico--xl" /><p><b>{replay.message}</b></p>
          <button type="button" className="btn btn--secondary btn--sm" onClick={onBack}>返回数据列表</button>
        </Stage>
      );
    default:
      return null;
  }
}

function wave(seed: number, t: number) {
  const a = (seed % 7) / 7;
  return Math.sin(t * 0.55 + a * 3) * 0.55 + Math.sin(t * 1.3 + a * 5) * 0.25 + Math.sin(t * 0.17 + a) * 0.2;
}

function curve(seed: number, dur: number, lag: number, gain: number, noise = 0) {
  const pts = [];
  const n = 140;
  for (let i = 0; i <= n; i++) {
    const t = (i / n) * dur;
    const y = wave(seed, t - lag) * gain + (noise ? Math.sin(i * 2.7) * noise : 0);
    pts.push(`${((i / n) * W).toFixed(1)},${(H / 2 - y * (H / 2.6)).toFixed(1)}`);
  }
  return `M${pts.join("L")}`;
}

/** Mock-mode sketch of the Rerun Web viewer: curves, field-mark ticks and a seekable timeline. */
export function ViewerSketch({ q, ui, set, onTogglePlay }: { q: Qc; ui: ViewerUi; set: (patch: Partial<ViewerUi>) => void; onTogglePlay: () => void }) {
  const v = q.viewer;
  const dur = Math.max(1, v.duration);
  const cursor = Math.min(ui.cursor, dur);
  const x = (t: number) => ((t / dur) * W).toFixed(1);
  const seed = [...v.seed].reduce((a, c) => a + c.charCodeAt(0), 0);
  const frame = Math.round(cursor * 30);
  return (
    <div className="rr" aria-label="离线回放视图">
      <div className="rr__bar">
        <span className="rr__brand">Rerun</span>
        <div className="rr__tabs" role="tablist">
          {TABS.map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={ui.tab === id} className={ui.tab === id ? "is-on" : ""} onClick={() => set({ tab: id })}>{label}</button>
          ))}
        </div>
        <span className="spacer" />
        <span className="rr__legend"><i className="ref" />reference<i className="wbc" />wbc<i className="act" />actual</span>
      </div>
      <svg className="qc-plot" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="三路关节曲线示意">
        <g className="qc-plot__grid">{[0.25, 0.5, 0.75].map((f) => <line key={f} x1="0" x2={W} y1={H * f} y2={H * f} />)}</g>
        {ui.tab === "quality" ? (
          <>
            <path className="qc-plot__q" d={`M0,40 L${x(dur * 0.31)},40 L${x(dur * 0.31)},180 L${x(dur * 0.34)},180 L${x(dur * 0.34)},40 L${W},40`} />
            <text className="qc-plot__note" x="12" y={H - 12}>数据质量 (1 = 新鲜, 0 = 超过新鲜度阈值): 在此页签目检"质量为 0"的时段</text>
          </>
        ) : (
          <>
            <path className="qc-plot__ref" d={curve(seed, dur, 0, 1)} />
            <path className="qc-plot__wbc" d={curve(seed, dur, 0.12, 0.96)} />
            <path className="qc-plot__act" d={curve(seed, dur, 0.24, 0.92, ui.tab === "hands" ? 0.04 : 0.015)} />
          </>
        )}
        {v.marks.map((m) => (
          <g key={m.elapsed_s} className={cx("qc-plot__mark", ui.highlight === m.elapsed_s && "is-hl")}>
            <line x1={x(m.elapsed_s)} x2={x(m.elapsed_s)} y1="0" y2={H} />
            <text x={+x(m.elapsed_s) + 6} y="16">{m.at} {m.tag}</text>
          </g>
        ))}
        <line className="qc-plot__cursor" x1={x(cursor)} x2={x(cursor)} y1="0" y2={H} />
      </svg>
      {v.ego && (
        <div className="qc-video">
          {v.video_frames.map((f) => (
            <div key={f.topic} className="qc-video__eye"><span>{f.label}</span><span className="tnum">帧 {Math.min(frame, f.frames)} / {f.frames}</span></div>
          ))}
        </div>
      )}
      <div className="rr__time">
        <button type="button" className="icon-btn icon-btn--dark" aria-label={ui.playing ? "暂停" : "播放"} onClick={onTogglePlay}>
          <Ico name={ui.playing ? "pause" : "play"} className="ico--sm" />
        </button>
        <div className="rr__track">
          <input type="range" min={0} max={dur.toFixed(1)} step={0.1} value={cursor.toFixed(1)} aria-label="时间轴" onChange={(ev) => set({ cursor: Number(ev.target.value) })} />
          {v.marks.map((m) => <span key={m.elapsed_s} className="rr__tick" style={{ left: `${(m.elapsed_s / dur) * 100}%` }} title={`${m.at} ${m.tag}`} />)}
        </div>
        <span className="tnum rr__clock">{fmtElapsed(cursor)} / {fmtElapsed(dur)}</span>
      </div>
      <p className="rr__note">模拟模式以静态示意代替 Rerun Web 查看器; 连接实机环境时为同源嵌入的 iframe (/replay/&lt;viewer_id&gt;/viewer/). 时间轴上的红色刻度来自采集页的现场异常标记.</p>
    </div>
  );
}

export function ViewerFrame({ replay }: { replay: ReplayView }) {
  if (!replay.iframe_url) return null;
  return <iframe className="qc-iframe" title="Rerun 离线回放查看器" src={replay.iframe_url} allow="fullscreen" />;
}
