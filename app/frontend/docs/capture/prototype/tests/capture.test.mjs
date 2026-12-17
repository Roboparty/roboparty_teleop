import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { createMockBackend } from "../mock-backend.js";
import { renderBeats } from "../view/beats.js";
import { renderOverlay } from "../view/dialogs.js";
import { T } from "../mock/config.js";
import { mountDemoPanel } from "../demo/panel.js";

const bundle = readFileSync(new URL("../capture.bundle.js", import.meta.url), "utf8");
const entry = "// app/frontend/docs/capture/prototype/main.js";
assert.ok(bundle.includes(entry), "The checked-in bundle must contain its main entry");

// Exercise the script loaded by index.html as well as its source modules.
// Expose its internal mock and pure renderers without mounting a browser page.
const bundleForTest = bundle.slice(0, bundle.indexOf(entry))
  + "globalThis.captureTest = { createMockBackend, renderBeats, renderOverlay, mountDemoPanel };\n})();";

function setup(t, kind, preset = "ready") {
  let time = 1797498000000;
  let nextId = 0;
  const timers = new Map();
  const setTimeout = (fn, ms) => {
    timers.set(++nextId, { at: time + ms, fn });
    return nextId;
  };
  const clearTimeout = (id) => timers.delete(id);
  class Clock extends Date { static now() { return time; } }
  let api;
  if (kind === "source") {
    t.mock.method(Date, "now", () => time);
    t.mock.method(globalThis, "setTimeout", setTimeout);
    t.mock.method(globalThis, "clearTimeout", clearTimeout);
    api = { createMockBackend, renderBeats, renderOverlay, mountDemoPanel };
  } else {
    const context = vm.createContext({ console, Date: Clock, setTimeout, clearTimeout, document: { activeElement: null } });
    vm.runInContext(bundleForTest, context);
    api = context.captureTest;
  }
  const backend = api.createMockBackend();
  backend.reset(preset);
  t.after(() => timers.clear());
  function advance(ms) {
    const end = time + ms;
    for (;;) {
      const next = [...timers].filter(([, value]) => value.at <= end)
        .sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      timers.delete(next[0]);
      time = next[1].at;
      next[1].fn();
    }
    time = end;
  }
  async function command(name, args = {}, ms = T.ack) {
    const result = backend.command(name, args);
    advance(ms);
    return await result;
  }
  async function timeout(result = "recording") {
    backend.demo.set("startTimeout", true);
    backend.demo.set("startResult", result);
    assert.equal((await command("record_start")).ok, true);
    advance(T.resultUnknown);
    assert.equal(backend.view().resultUnknown, true);
  }
  return { backend, advance, command, timeout, api };
}

for (const kind of ["source", "bundle"]) {
  const check = (name, fn) => test(`${kind} / ${name}`, fn);

  check("demo timeout selector forwards and retains every board outcome", (t) => {
    const { backend, api } = setup(t, kind);
    if (kind === "source") {
      const original = Object.getOwnPropertyDescriptor(globalThis, "document");
      Object.defineProperty(globalThis, "document", { configurable: true, value: { activeElement: null } });
      t.after(() => {
        if (original) Object.defineProperty(globalThis, "document", original);
        else delete globalThis.document;
      });
    }
    const events = new Map();
    const host = { dataset: {}, children: [], innerHTML: "", addEventListener: (name, fn) => events.set(name, fn) };
    api.mountDemoPanel(host, { backend, collapsed: false, onPreset() {} });
    for (const value of ["idle", "starting", "recording"]) {
      const target = { dataset: { demo: "startResult" }, tagName: "SELECT", value, hasAttribute: () => false };
      target.closest = () => target;
      events.get("change")({ type: "change", target, stopPropagation() {} });
      assert.equal(backend.view().demo.startResult, value);
      assert.ok(host.innerHTML.includes(`<option value="${value}" selected>`));
    }
  });

  check("normal segment supports parallel saving/restore and manual review", async (t) => {
    const { backend: b, command, advance } = setup(t, kind);
    assert.equal((await command("follow")).ok, true);
    assert.equal((await command("record_start")).error, "跟随过渡中, 请保持站稳, 过渡结束后再开始录制");
    advance(T.transition);
    await command("record_start");
    advance(T.startConfirm);
    assert.equal(b.view().statusbar.recording.text, "录制中");
    await command("stop_save");
    assert.equal(b.view().mode, "saving");
    assert.equal(b.view().beats.primary.cmd, "restore");
    await command("restore");
    advance(Math.max(T.saving, T.transition));
    assert.equal(b.view().mode, "capturing");
    assert.equal(b.view().review.opened, false);
    assert.equal(b.view().beats.primary.cmd, "open_review");
    await command("open_review");
    assert.equal(b.view().mode, "review");
    await command("accept", { completion: "成功" });
    assert.equal(b.view().mode, "ready");
    assert.equal(b.view().beats.primary.cmd, "follow");
  });

  for (const preset of ["draft", "ready", "following"]) {
    check(`board stop rejects running teleop in ${preset}`, async (t) => {
      const { backend: b, command } = setup(t, kind, preset);
      assert.equal(b.view().boardServices.canStop, false);
      assert.ok(b.view().boardServices.stopReason);
      const result = await command("board_services_stop", { confirmed: true });
      assert.ok(result.error);
      assert.equal(b.view().boardServices.state, "running");
    });
  }

  check("board stop requires fresh idle or an exited capture session", async (t) => {
    const { backend: b, command } = setup(t, kind, "initial");
    b.demo.robotLink(false);
    assert.equal(b.view().boardServices.canStop, false);
    assert.match((await command("board_services_stop", { confirmed: true })).error, /无法确认板端空闲/);
    b.demo.boardState("partial"); // Known SSH state, capture_session has exited.
    assert.equal(b.view().boardServices.canStop, true);
    const prompt = await command("board_services_stop");
    assert.equal(prompt.confirm.code, "BOARD_SERVICES_STOP");
    assert.equal((await command("board_services_stop", { confirmed: true }, T.boardStop)).ok, true);
    assert.equal(b.view().boardServices.state, "stopped");
  });

  check("board stop rechecks safety after confirmation and before execution", async (t) => {
    const { backend: b, command, advance } = setup(t, kind, "initial");
    const prompt = await command("board_services_stop");
    assert.equal(prompt.confirm.code, "BOARD_SERVICES_STOP");
    b.demo.robotLink(false);
    assert.ok((await command("board_services_stop", { confirmed: true })).error);
    b.demo.robotLink(true);
    const stop = b.command("board_services_stop", { confirmed: true });
    b.demo.robotLink(false);
    advance(T.boardStop);
    assert.equal((await stop).code, "BOARD_STOP_BLOCKED");
    assert.equal(b.view().boardServices.state, "running");
    assert.equal(b.view().boardServices.lastResult.status, "failed");
  });

  check("board stop blocks concurrent device startup and robot control", async (t) => {
    const { backend: b, command, advance } = setup(t, kind, "initial");
    const stopping = b.command("board_services_stop", { confirmed: true });
    assert.equal((await command("select_device", { device: "pnlink" }, 0)).code, "BUSY");
    advance(T.boardStop / 2);
    const control = b.command("robot_control", { action: "stop_inference" });
    advance(T.boardStop / 2);
    assert.equal((await stopping).code, "BOARD_STOP_BLOCKED");
    advance(T.robotControl);
    await control;
    assert.equal(b.view().boardServices.state, "running");
  });

  check("end wizard exits the teleop process before stopping board services", async (t) => {
    const { backend: b, command } = setup(t, kind);
    await command("wizard_open");
    await command("wizard_set", { field: "robotSupported", value: true });
    await command("exit_teleop", {}, T.exitTeleop);
    assert.equal(b.view().checks.find((c) => c.id === "device").deviceSelect.state, "none");
    assert.equal(b.view().boardServices.canStop, true);
    await command("board_services_stop", { confirmed: true }, T.boardStop);
    assert.equal(b.view().wizard.boardClosed, true);
    await command("wizard_close");
    assert.equal(b.view().batch.state, "draft");
    assert.equal(b.view().batch.taskId, null);
  });

  check("unknown start result blocks follow, including after restore and in hold", async (t) => {
    const { backend: b, command, advance, timeout } = setup(t, kind, "following");
    await timeout();
    assert.equal((await command("record_start")).code, "RESULT_UNKNOWN");
    assert.equal((await command("follow")).code, "RESULT_UNKNOWN");
    b.demo.inputFault(true);
    b.demo.inputFault(false);
    assert.equal((await command("follow")).code, "RESULT_UNKNOWN");
    await command("restore");
    advance(T.transition);
    assert.equal((await command("follow", { who: "操作员 (键盘)" })).code, "RESULT_UNKNOWN");
    assert.equal((await command("record_start")).code, "RESULT_UNKNOWN");
  });

  check("disconnected refresh retains unknown until fresh recording is available", async (t) => {
    const { backend: b, command, timeout } = setup(t, kind, "following");
    await timeout();
    b.demo.robotLink(false);
    assert.equal((await command("refresh_status", {}, T.refresh)).code, "RECORD_UNKNOWN");
    assert.equal(b.view().resultUnknown, true);
    assert.equal(b.view().statusbar.recording.text, "状态未知");
    b.demo.robotLink(true);
    assert.equal(b.view().resultUnknown, true);
    assert.equal((await command("refresh_status", {}, T.refresh)).ok, true);
    assert.equal(b.view().resultUnknown, false);
    assert.equal(b.view().statusbar.recording.text, "录制中");
    assert.ok(b.view().seg.sessionId);
  });

  check("refresh rechecks connectivity when its receipt arrives", async (t) => {
    const { backend: b, command, advance, timeout } = setup(t, kind, "following");
    await timeout();
    const refresh = b.command("refresh_status");
    b.demo.robotLink(false);
    advance(T.refresh);
    assert.equal((await refresh).code, "RECORD_UNKNOWN");
    assert.equal(b.view().resultUnknown, true);
    assert.ok((await command("follow")).error);
  });

  check("fresh idle clears the unknown request and allows a new segment", async (t) => {
    const { backend: b, command, advance, timeout } = setup(t, kind, "following");
    await timeout("idle");
    b.demo.robotLink(false);
    assert.equal((await command("refresh_status", {}, T.refresh)).code, "RECORD_UNKNOWN");
    b.demo.robotLink(true);
    assert.equal((await command("refresh_status", {}, T.refresh)).ok, true);
    assert.equal(b.view().resultUnknown, false);
    assert.equal(b.view().seg, null);
    assert.equal(b.view().statusbar.recording.text, "待录制");
    assert.equal(b.view().beats.primary.cmd, "restore");
    await command("restore");
    advance(T.transition);
    await command("set_check", { field: "robotReady", value: true });
    assert.equal(b.view().beats.primary.cmd, "follow");
    assert.equal((await command("follow")).ok, true);
    advance(T.transition);
    assert.equal((await command("record_start")).ok, true);
    advance(T.startConfirm);
    assert.equal(b.view().statusbar.recording.text, "录制中");
  });

  check("starting board state preserves the unknown result", async (t) => {
    const { backend: b, command, timeout } = setup(t, kind, "following");
    await timeout("starting");
    assert.equal((await command("refresh_status", {}, T.refresh)).code, "RESULT_UNKNOWN");
    assert.equal(b.view().resultUnknown, true);
    assert.ok(b.view().seg);
  });

  for (const order of [["stop_save", "wrap_up"], ["wrap_up", "stop_save"]]) {
    check(`${order.join(" then ")} executes exactly one save`, async (t) => {
      const { backend: b, command, advance } = setup(t, kind, "capturing");
      const savedBefore = b.view().log.filter((e) => e.text === "录制已保存").length;
      const first = b.command(order[0]);
      const blocked = await b.command(order[1]);
      assert.equal(blocked.code, "BUSY");
      assert.equal(b.view().more.wrap_up?.hard?.length > 0, true);
      advance(T.ack);
      assert.equal((await first).ok, true);
      advance(T.saving + T.transition);
      assert.ok(b.view().review);
      assert.equal(b.view().log.filter((e) => e.text === "录制已保存").length, savedBefore + 1);
      await command("open_review");
      await command("accept", { completion: "成功" });
      assert.equal(b.view().batch.total, 5);
    });
  }

  check("wrap-up waits for an in-flight restore while stop/save remains independent", async (t) => {
    const { backend: b, advance } = setup(t, kind, "capturing");
    const restore = b.command("restore");
    assert.equal((await b.command("wrap_up")).code, "BUSY");
    const stop = b.command("stop_save");
    advance(T.ack);
    assert.equal((await restore).ok, true);
    assert.equal((await stop).ok, true);
    advance(T.transition + T.saving);
    assert.equal(b.view().statusbar.teleop.text, "待启动");
    assert.ok(b.view().review);
  });

  for (const action of ["accept", "defer", "redo"]) {
    for (const phase of ["following", "hold", "restoring"]) {
      check(`${action} during ${phase} preserves review freedom and resets the next segment`, async (t) => {
        const { backend: b, command, advance, api } = setup(t, kind, "reviewFollowing");
        if (phase === "hold") { b.demo.inputFault(true); b.demo.inputFault(false); }
        if (phase === "restoring") await command("restore");
        assert.equal((await command(action, { completion: "成功" })).ok, true);
        assert.equal(b.view().review, null);
        assert.equal(b.view().checks.find((c) => c.id === "publish").pass, false);
        assert.equal((await command("record_start")).code, "NOT_STANDBY");
        assert.equal((await command("follow")).code, "NOT_STANDBY");
        if (phase !== "restoring") {
          assert.equal(b.view().beats.primary.cmd, "restore");
          assert.match(api.renderBeats(b.view(), null), /下一段开始前请先复原/);
          assert.equal((await command("restore")).ok, true);
        } else assert.equal(b.view().beats.primary.processing, true);
        advance(T.transition);
        assert.equal(b.view().mode, "ready");
        assert.equal(b.view().beats.primary.cmd, "follow");
        assert.equal((await command("follow")).ok, true);
        advance(T.transition);
        assert.equal((await command("record_start")).ok, true);
      });
    }
  }

  for (const result of ["saved", "incomplete", "missing"]) {
    check(`${result} duration excludes saving latency and remains stable during restore`, async (t) => {
      const { backend: b, command, advance } = setup(t, kind, "capturing");
      b.demo.set("nextResult", result);
      await command("stop_save");
      const duration = b.elapsed();
      advance(500);
      assert.equal(b.elapsed(), duration);
      await command("restore");
      assert.equal(b.elapsed(), duration);
      advance(T.saving + T.transition);
      assert.equal(b.view().review.duration, duration);
      assert.equal(b.view().review.result, result === "incomplete" ? "incomplete" : "saved");
      assert.equal(b.view().review.missingTopics.length, result === "missing" ? 1 : 0);
    });
  }

  check("stopping a recording with unknown status freezes duration at stop", async (t) => {
    const { backend: b, command, advance } = setup(t, kind, "capturing");
    b.demo.robotLink(false);
    advance(700);
    await command("stop_save");
    const duration = b.elapsed();
    advance(T.saving);
    assert.equal(b.view().review.duration, duration);
  });

  check("recording faults preserve the stop/save entry", (t) => {
    const { backend: b } = setup(t, kind, "capturing");
    b.demo.inputFault(true);
    assert.equal(b.view().mode, "capturing");
    assert.equal(b.view().beats.primary.cmd, "stop_save");
    b.demo.robotLink(false);
    assert.equal(b.view().recUnknown, true);
    assert.equal(b.view().beats.primary.cmd, "stop_save");
    assert.equal(b.view().beats.primary.enabled, true);
  });

  check("trial completion still opens its wizard and blocks another recording", async (t) => {
    const { backend: b, command } = setup(t, kind, "trialReview");
    await command("accept", { completion: "成功" });
    assert.ok(b.view().wizard);
    await command("wizard_close");
    assert.equal(b.view().beats.primary.cmd, "wizard_open");
    assert.equal((await command("record_start")).code, "TRIAL_DONE");
    assert.equal((await command("follow")).code, "TRIAL_DONE");
  });

  check("read-only browser commands remain blocked", async (t) => {
    const { backend: b, command } = setup(t, kind);
    b.demo.shell("readOnly", true);
    assert.equal((await command("follow")).code, "NOT_OPERATOR");
  });
}
