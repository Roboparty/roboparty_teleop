import { CHANNELS } from "./config.js";
import { now } from "./time.js";

export function telemetryView(state) {
  const live = state.deviceState === "connected";
  return Object.keys(CHANNELS).map((ch) => {
    let link = "none";
    if (live) link = "live";
    if (live && state.device === "pico" && !state.picoHands && ch !== "body") link = "nodata";
    if (state.inputFault && state.inputFault.ch === ch) link = "stale";
    return { ch, name: CHANNELS[ch], state: link };
  });
}
// 遥测读数 (约 5 Hz 刷新), 单独提供, 不进入视图签名.
export function telemetryReadings(state) {
  const out = {};
  for (const t of telemetryView(state)) {
    if (t.state === "live") out[t.ch] = { hz: 49.6 + Math.random() * 0.6, age: Math.round(8 + Math.random() * 10) };
    else if (t.state === "stale") out[t.ch] = { hz: null, age: now() - state.inputFault.at + 300 };
    else out[t.ch] = { hz: null, age: null };
  }
  return out;
}
