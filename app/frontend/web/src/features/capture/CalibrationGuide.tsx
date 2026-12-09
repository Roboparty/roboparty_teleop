import React, { useEffect } from "react";
import type { CalibrationView } from "../../shared/api/generated/ws-stream";
import { Icon } from "../../shared/components/Icon";

const POSE_INFO: Record<string, { file: string; caption: string }> = {
  "V-Pose": {
    file: "v_pose.webp",
    caption: "双手在身前并拢, 四指伸直并与地面平行, 拇指与四指约 45°",
  },
  "B-Pose": {
    file: "b_pose.webp",
    caption: "保持双手并拢, 拇指与四指约 45°, 缓慢连续转到图中姿势",
  },
  "T-Pose": {
    file: "t_pose.webp",
    caption: "双臂向两侧平举与地面平行, 掌心向下保持稳定",
  },
  "A-Pose": {
    file: "a_pose.webp",
    caption: "双臂自然下垂微张约 30°, 身体站直保持稳定",
  },
};

function resolvePose(pose: string, stage: number): { title: string; src: string | null; caption: string } {
  const lower = pose.toLowerCase();
  if (lower.includes("vb")) {
    const pick = stage >= 3 ? "B-Pose" : "V-Pose";
    return {
      title: pick,
      src: `/api/v1/pose-assets/${POSE_INFO[pick].file}`,
      caption: POSE_INFO[pick].caption,
    };
  }
  const key = Object.keys(POSE_INFO).find((k) => lower.includes(k.slice(0, 1).toLowerCase() + "-pose"));
  if (key) {
    return {
      title: pose || key,
      src: `/api/v1/pose-assets/${POSE_INFO[key].file}`,
      caption: POSE_INFO[key].caption,
    };
  }
  return {
    title: pose || "标定动作",
    src: null,
    caption: "按设备返回的动作名摆好姿势并保持稳定",
  };
}

export function CalibrationGuide({
  calib,
  onCommand,
  onNote,
}: {
  calib: CalibrationView;
  onCommand: (cmd: string, args?: Record<string, unknown>) => void;
  onNote: (text: string) => void;
}): React.ReactElement {
  const running = calib.stage > 1 && calib.stage < 5;

  // Esc closes calibration ONLY when not actively running (design.md §5.5 & §7.4).
  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key !== "Escape") return;
      ev.preventDefault();
      ev.stopPropagation();
      if (running) {
        onNote("标定进行中, 如需中止请点右上角「取消标定」");
        return;
      }
      onCommand("calib_close");
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [running, onCommand, onNote]);

  const stepNames = ["就位", "倒计时", "采集", "等待结果", "完成"];
  const poseInfo = resolvePose(calib.stage === 1 ? "V-Pose" : calib.pose || "V-Pose", calib.stage);
  const progress = calib.progress ?? 0;
  const circumference = 2 * Math.PI * 68;
  const closeLabel =
    calib.stage === 5 && !calib.failed ? "返回准备清单" : running ? "取消标定, 本次标定作废" : "取消标定";

  return (
    <div className="calib" role="dialog" aria-modal="true" aria-labelledby="cal-title">
      <header className="calib__head">
        <h2 className="calib__title" id="cal-title">
          PN-Link 标定
        </h2>
        <ol className="calib__steps" aria-label="标定步骤">
          {stepNames.map((name, i) => {
            const k = i + 1;
            const cls =
              k < calib.stage || (k === 5 && calib.stage === 5 && !calib.failed)
                ? "is-done"
                : k === calib.stage
                  ? "is-current"
                  : "";
            return (
              <li key={name} className={cls} aria-current={k === calib.stage ? "step" : undefined}>
                {"①②③④⑤"[i]} {name}
              </li>
            );
          })}
        </ol>
        <button
          type="button"
          className="head-btn"
          aria-label={running ? closeLabel : `${closeLabel} (Esc)`}
          title={running ? closeLabel : `${closeLabel} (Esc)`}
          onClick={() => onCommand("calib_close")}
        >
          <Icon name="close" />
        </button>
      </header>

      <div className="calib__body">
        {calib.stage === 1 && (
          <>
            <div className="calib__panel">
              <h3>就位</h3>
              <p>传感器和手套已固定, 站到标定位置. 页面已先让目标复原 (标定只在复原状态接受).</p>
              <label className="check" style={{ marginBottom: 20 }}>
                <input
                  type="checkbox"
                  checked={calib.ready}
                  autoFocus
                  onChange={(ev) => onCommand("calib_ready", { value: ev.target.checked })}
                />
                <span>传感器和手套已固定, 已站到标定位置</span>
              </label>
              <div>
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={!calib.ready}
                  onClick={() => onCommand("calib_start")}
                >
                  开始
                </button>
              </div>
            </div>
            {poseInfo.src && (
              <figure className="calib__pose">
                <img src={poseInfo.src} alt={`${poseInfo.title} 示意`} />
                <figcaption>接下来先摆 V-Pose: {poseInfo.caption}</figcaption>
              </figure>
            )}
          </>
        )}

        {calib.stage === 2 && (
          <>
            <div className="calib__panel" aria-live="polite">
              <span className="calib__pose-name">{poseInfo.title}</span>
              <div className="calib__count">{calib.countdown ?? "…"}</div>
              <h3>摆好 {poseInfo.title}, 保持稳定</h3>
              <p>倒计时结束后出现进度, 再开始转向下一动作. 不要提前.</p>
            </div>
            {poseInfo.src && (
              <figure className="calib__pose">
                <img src={poseInfo.src} alt={`${poseInfo.title} 示意`} />
                <figcaption>{poseInfo.caption}</figcaption>
              </figure>
            )}
          </>
        )}

        {calib.stage === 3 && (
          <>
            <div className="calib__panel">
              <span className="calib__pose-name">{poseInfo.title}</span>
              <svg
                className="ring"
                viewBox="0 0 160 160"
                role="progressbar"
                aria-label="采集进度"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress}
              >
                <circle className="bg" cx="80" cy="80" r="68" />
                <circle
                  className="fg"
                  cx="80"
                  cy="80"
                  r="68"
                  strokeDasharray={circumference}
                  strokeDashoffset={circumference * (1 - progress / 100)}
                />
                <text x="80" y="92" textAnchor="middle">
                  {progress}%
                </text>
              </svg>
              <h3>缓慢, 连续地转到 {poseInfo.title}</h3>
              <p>保持动作平稳, 不要提前完成.</p>
            </div>
            {poseInfo.src && (
              <figure className="calib__pose">
                <img src={poseInfo.src} alt={`${poseInfo.title} 示意`} />
                <figcaption>{poseInfo.caption}</figcaption>
              </figure>
            )}
          </>
        )}

        {calib.stage === 4 && (
          <div className="calib__panel" role="status">
            <div className="calib__result" style={{ color: "var(--rp-primary)" }}>
              <span className="spin" aria-hidden="true" />
              <h3 style={{ margin: 0 }}>请保持不动, 等待设备结果</h3>
            </div>
            <p style={{ marginTop: 12 }}>进度已到 100%, 设备返回最终结果前不代表成功.</p>
          </div>
        )}

        {calib.stage === 5 && calib.failed && (
          <div className="calib__panel" role="alert">
            <div className="calib__result calib__result--err">
              <Icon name="error" className="ico--lg" />
              <h3 style={{ margin: 0 }}>标定失败</h3>
            </div>
            <p style={{ marginTop: 12 }}>{calib.failed}</p>
            <div className="cl-actions">
              <button type="button" className="btn btn--primary" autoFocus onClick={() => onCommand("calib_retry")}>
                重试
              </button>
            </div>
          </div>
        )}

        {calib.stage === 5 && !calib.failed && (
          <div className="calib__panel" role="status">
            <div className="calib__result calib__result--ok">
              <Icon name="check" className="ico--lg" />
              <h3 style={{ margin: 0 }}>标定完成</h3>
            </div>
            <p style={{ marginTop: 12 }}>请返回准备清单核对实时预览.</p>
            <div className="cl-actions">
              <button type="button" className="btn btn--primary" autoFocus onClick={() => onCommand("calib_close")}>
                返回准备清单
              </button>
            </div>
          </div>
        )}
      </div>

      <footer className="calib__foot">
        <span className="help">
          设备要求其他动作 (T-Pose, A-Pose 等) 时, 以设备返回的动作名为准. 标定成功后不要提前跟随.
        </span>
      </footer>
    </div>
  );
}
