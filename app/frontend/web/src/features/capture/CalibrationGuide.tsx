import React, { useEffect } from "react";
import { API_BASE } from "../../shared/api/http";
import type { CalibrationView } from "../../shared/api/generated/ws-stream";
import { Button } from "../../shared/components/Button";
import { Icon } from "../../shared/components/Icon";
import type { RunCommand } from "./captureView";

const STEP_NAMES = ["① 就位", "② 倒计时", "③ 采集", "④ 等待结果", "⑤ 完成"];
const DONE_STAGE = 5;
const RING_R = 68;
const RING_C = 2 * Math.PI * RING_R;

const POSE_INFO: Record<string, { file: string; caption: string }> = {
  "V-Pose": { file: "v_pose.webp", caption: "双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°" },
  "B-Pose": { file: "b_pose.webp", caption: "保持双手并拢, 拇指与四指约 45°, 缓慢连续转到图中姿势" },
  "T-Pose": { file: "t_pose.webp", caption: "双臂向两侧平举与地面平行, 掌心向下保持稳定" },
  "A-Pose": { file: "a_pose.webp", caption: "双臂自然下垂微张约 30°, 身体站直保持稳定" },
};

interface Pose {
  title: string;
  src: string | null;
  caption: string;
}

/** Maps the device-reported pose name to an illustration; "VB" switches from V to B at stage 3. */
function resolvePose(pose: string, stage: number): Pose {
  const lower = pose.toLowerCase();
  const key = lower.includes("vb")
    ? stage >= 3
      ? "B-Pose"
      : "V-Pose"
    : Object.keys(POSE_INFO).find((k) => lower.includes(k.toLowerCase()));
  if (!key) return { title: pose || "标定动作", src: null, caption: "按设备返回的动作名摆好姿势并保持稳定" };
  const info = POSE_INFO[key];
  return { title: lower.includes("vb") ? key : pose, src: `${API_BASE}/pose-assets/${info.file}`, caption: info.caption };
}

function PoseFigure({ pose, caption = pose.caption }: { pose: Pose; caption?: string }): React.ReactElement | null {
  if (!pose.src) return null;
  return (
    <figure className="calib__pose">
      <img src={pose.src} alt={`${pose.title} 示意`} />
      <figcaption>{caption}</figcaption>
    </figure>
  );
}

function ProgressRing({ progress }: { progress: number }): React.ReactElement {
  return (
    <svg
      className="ring"
      viewBox="0 0 160 160"
      role="progressbar"
      aria-label="采集进度"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={progress}
    >
      <circle className="bg" cx="80" cy="80" r={RING_R} />
      <circle
        className="fg"
        cx="80"
        cy="80"
        r={RING_R}
        strokeDasharray={RING_C}
        strokeDashoffset={RING_C * (1 - progress / 100)}
      />
      <text x="80" y="92" textAnchor="middle">
        {progress}%
      </text>
    </svg>
  );
}

function Result({
  tone,
  role,
  title,
  text,
  children,
}: {
  tone: "busy" | "ok" | "err";
  role: "status" | "alert";
  title: string;
  text: string;
  children?: React.ReactNode;
}): React.ReactElement {
  const icon = {
    busy: <span className="spin" aria-hidden="true" />,
    ok: <Icon name="check" className="ico--lg" />,
    err: <Icon name="error" className="ico--lg" />,
  }[tone];
  return (
    <div className="calib__panel" role={role}>
      <div className={`calib__result calib__result--${tone}`}>
        {icon}
        <h3>{title}</h3>
      </div>
      <p>{text}</p>
      {children && <div className="cl-actions">{children}</div>}
    </div>
  );
}

function StageBody({ calib, onCommand }: { calib: CalibrationView; onCommand: RunCommand }): React.ReactElement | null {
  const pose = resolvePose(calib.stage === 1 ? "V-Pose" : calib.pose || "V-Pose", calib.stage);
  const progress = calib.progress ?? 0;

  switch (calib.stage) {
    case 1:
      return (
        <>
          <div className="calib__panel">
            <h3>就位</h3>
            <p>传感器和手套已固定, 站到标定位置. 页面已先让目标复原 (标定只在复原状态接受).</p>
            <label className="check calib__check">
              <input
                type="checkbox"
                checked={calib.ready}
                autoFocus
                onChange={(ev) => onCommand("calib_ready", { value: ev.target.checked })}
              />
              <span>传感器和手套已固定, 已站到标定位置</span>
            </label>
            <div>
              <Button variant="primary" disabled={!calib.ready} onClick={() => onCommand("calib_start")}>
                开始
              </Button>
            </div>
          </div>
          <PoseFigure pose={pose} caption={`接下来先摆 V-Pose: ${pose.caption}`} />
        </>
      );
    case 2:
      return (
        <>
          <div className="calib__panel" aria-live="polite">
            <span className="calib__pose-name">{pose.title}</span>
            <div className="calib__count">{calib.countdown ?? "…"}</div>
            <h3>摆好 {pose.title}, 保持稳定</h3>
            <p>倒计时结束后出现进度, 再开始转向下一动作. 不要提前.</p>
          </div>
          <PoseFigure pose={pose} />
        </>
      );
    case 3:
      return (
        <>
          <div className="calib__panel">
            <span className="calib__pose-name">{pose.title}</span>
            <ProgressRing progress={progress} />
            <h3>缓慢, 连续地转到 {pose.title}</h3>
            <p>保持动作平稳, 不要提前完成.</p>
          </div>
          <PoseFigure pose={pose} />
        </>
      );
    case 4:
      return (
        <Result tone="busy" role="status" title="请保持不动, 等待设备结果" text="进度已到 100%, 设备返回最终结果前不代表成功." />
      );
    case DONE_STAGE:
      return calib.failed ? (
        <Result tone="err" role="alert" title="标定失败" text={calib.failed}>
          <Button variant="primary" autoFocus onClick={() => onCommand("calib_retry")}>
            重试
          </Button>
        </Result>
      ) : (
        <Result tone="ok" role="status" title="标定完成" text="请返回准备清单核对实时预览.">
          <Button variant="primary" autoFocus onClick={() => onCommand("calib_close")}>
            返回准备清单
          </Button>
        </Result>
      );
    default:
      return null;
  }
}

export function CalibrationGuide({
  calib,
  onCommand,
  onNote,
}: {
  calib: CalibrationView;
  onCommand: RunCommand;
  onNote: (text: string) => void;
}): React.ReactElement {
  const running = calib.stage > 1 && calib.stage < DONE_STAGE;
  const succeeded = calib.stage === DONE_STAGE && !calib.failed;

  // Esc closes calibration only while it is not running (design.md §5.5 & §7.4).
  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key !== "Escape") return;
      ev.preventDefault();
      ev.stopPropagation();
      if (running) onNote("标定进行中, 如需中止请点右上角「取消标定」");
      else onCommand("calib_close");
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [running, onCommand, onNote]);

  const closeLabel = succeeded ? "返回准备清单" : running ? "取消标定, 本次标定作废" : "取消标定";
  const closeHint = running ? closeLabel : `${closeLabel} (Esc)`;

  return (
    <div className="calib" role="dialog" aria-modal="true" aria-labelledby="cal-title">
      <header className="calib__head">
        <h2 className="calib__title" id="cal-title">
          PN-Link 标定
        </h2>
        <ol className="calib__steps" aria-label="标定步骤">
          {STEP_NAMES.map((name, i) => {
            const k = i + 1;
            const cls = k < calib.stage || (k === DONE_STAGE && succeeded) ? "is-done" : k === calib.stage ? "is-current" : "";
            return (
              <li key={name} className={cls} aria-current={k === calib.stage ? "step" : undefined}>
                {name}
              </li>
            );
          })}
        </ol>
        <button
          type="button"
          className="head-btn"
          aria-label={closeHint}
          title={closeHint}
          onClick={() => onCommand("calib_close")}
        >
          <Icon name="close" />
        </button>
      </header>

      <div className="calib__body">
        <StageBody calib={calib} onCommand={onCommand} />
      </div>

      <footer className="calib__foot">
        <span className="help">
          设备要求其他动作 (T-Pose, A-Pose 等) 时, 以设备返回的动作名为准. 标定成功后不要提前跟随.
        </span>
      </footer>
    </div>
  );
}
