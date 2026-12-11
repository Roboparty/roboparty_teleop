import { syncAlerts } from "./mock/alerts.js";
import { executeCommand } from "./mock/commands.js";
import { createDemo } from "./mock/demo.js";
import { applyPreset, presets } from "./mock/presets.js";
import { ensureBatch, watchReady } from "./mock/readiness-transitions.js";
import { initialState, log } from "./mock/state.js";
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
    watchReady(state);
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

  // 页面自己的提示 (被拒绝的命令, 输入被还原, 只读原因等) 写入"最近操作", 不再弹浮动提示. 与最新一条相同时不重复写.
  function note(text, level = "info") {
    if (!text) return;
    const last = state.log[0];
    if (last && last.text === text && last.level === level) return;
    log(state, "页面", text, level);
    emit();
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
    note,
    telemetryReadings: () => telemetryReadings(state),
    elapsed: () => elapsed(state),
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    demo: createDemo({
      getState: () => state,
      emit,
      // 设备事件独立于浏览器操作租约, 仍复用业务守卫和状态推送.
      command: (cmd, args) => executeCommand({ state, emit, later, source: "device" }, cmd, args),
    }),
    presets,
    reset,
    fmt: { mmss, clock },
    getBatchName: () => state.batch?.name ?? null,
  };
}
