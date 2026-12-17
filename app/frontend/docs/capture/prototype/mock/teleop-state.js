import { AUX_NAMES, KEYS, T } from "./config.js";
import { now } from "./time.js";

function auxKey(state) {
  if (state.device === "pico" && state.deviceState === "connected") return "pico";
  if (state.aux.dj06 === "connected") return "dj06";
  if (state.aux.xbox === "connected") return "xbox";
  return null;
}
export function deviceWho(state) { const k = auxKey(state); return k ? `穿戴者 (${AUX_NAMES[k]})` : "穿戴者"; }
export function keysOf(state, cmd) {
  const k = KEYS[cmd];
  if (!k) return [];
  const out = [{ dev: "键盘", key: k.keyboard }];
  const a = auxKey(state);
  if (a) out.push({ dev: a === "pico" ? "PICO" : AUX_NAMES[a], key: k[a] });
  return out;
}
export function elapsed(state) {
  const r = state.rec;
  if (r.state === "recording") return (now() - r.startedAt) / 1000;
  if (r.state === "saving") return ((r.stoppedAt ?? r.frozenAt) - r.startedAt) / 1000;
  if (r.state === "unknown" && (r.wasRecording || state.orphan)) return (r.frozenAt - r.startedAt) / 1000;
  return 0;
}
export const inTransition = (state) => state.teleop === "following" && now() - state.followAt < T.transition;
export const recordingLike = (state) => !!state.seg && !state.orphan && (state.rec.state === "recording" || (state.rec.state === "unknown" && state.rec.wasRecording));
