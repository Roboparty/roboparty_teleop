import { T } from "./config.js";
import { log } from "./state.js";
import { now } from "./time.js";

export function newCalibration() {
  return { stage: 1, ready: false, countdown: 10, progress: 0, failed: null };
}

// 倒计时、采集和等待结果由后端定时器推进。
export function startCalibration(state, later, who) {
  const c = state.calib;
  c.stage = 2; c.countdown = 10; c.progress = 0; c.failed = null;
  // 开始标定后旧标定作废 (无论从哪个入口进入): 中途取消或失败需重新标定, 完成后需重新核对预览.
  state.calibrated = false;
  state.previewOk = false;
  log(state, who, "开始标定");
  const tick = () => {
    if (!state.calib || state.calib.stage !== 2) return;
    if (state.calib.countdown > 1) { state.calib.countdown -= 1; later(T.calibTick, tick); return; }
    state.calib.stage = 3;
    const t0 = now();
    const step = () => {
      if (!state.calib || state.calib.stage !== 3) return;
      state.calib.progress = Math.min(100, Math.round(((now() - t0) / T.calibCollect) * 100));
      if (state.calib.progress < 100) { later(200, step); return; }
      state.calib.stage = 4;
      later(T.calibWait, () => {
        if (!state.calib || state.calib.stage !== 4) return;
        state.calib.stage = 5;
        if (state.demo.calibFail) {
          state.demo.calibFail = false;
          state.calib.failed = "calibration failed: 动作不连续. 请缓慢, 连续地从 V-Pose 转到 B-Pose, 不要提前完成.";
          log(state, "系统", "标定失败", "error");
        } else {
          state.calibrated = true;
          log(state, "系统", "标定完成", "ok");
          later(1400, () => { if (state.calib && state.calib.stage === 5 && !state.calib.failed) state.calib = null; });
        }
      });
    };
    later(200, step);
  };
  later(T.calibTick, tick);
}
