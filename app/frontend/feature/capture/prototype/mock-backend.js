import { syncAlerts } from "./mock/alerts.js";
import { executeCommand } from "./mock/commands.js";
import { createDemo } from "./mock/demo.js";
import { applyPreset, presets } from "./mock/presets.js";
import { ensureBatch } from "./mock/readiness-transitions.js";
import { initialState } from "./mock/state.js";
import { telemetryReadings } from "./mock/telemetry.js";
import { elapsed } from "./mock/teleop-state.js";
import { clock, mmss } from "./mock/time.js";
import { buildView } from "./mock/view-model.js";

// 模拟 B4/B5/B6 的状态、命令回执和推送。定时器与订阅者由适配层持有。
export function createMockBackend() {
  let state = initialState();
  const timers = new Set();
  const listeners = new Set();

  function emit() {
    ensureBatch(state);
    syncAlerts(state);
    for (const listener of listeners) listener();
  }

  function later(ms, fn) {
    const id = setTimeout(() => {
      timers.delete(id);
      fn();
      emit();
    }, ms);
    timers.add(id);
  }

  function command(cmd, args) {
    return executeCommand({ state, emit, later }, cmd, args);
  }

  function reset(presetId = "initial") {
    for (const id of timers) clearTimeout(id);
    timers.clear();
    state = initialState();
    applyPreset(state, presetId);
    emit();
  }

  return {
    view: () => buildView(state),
    command,
    telemetryReadings: () => telemetryReadings(state),
    elapsed: () => elapsed(state),
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    demo: createDemo({ getState: () => state, emit, command }),
    presets,
    reset,
    fmt: { mmss, clock },
    getBatchName: () => state.batch?.name ?? null,
  };
}
