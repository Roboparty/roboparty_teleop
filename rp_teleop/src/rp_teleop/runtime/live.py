"""Five-process composition, supervised by the session thread."""

from dataclasses import replace
import multiprocessing as mp
import queue
import threading
import time

from ..contracts.frames import CHANNELS
from ..control.keyboard import keyboard_worker
from ..control.dj06 import dj06_worker
from ..control.gamepad import gamepad_worker
from ..control.console import colored, print_controls
from ..recording.client import RecordingClient
from ..outputs.ros2 import RosOutput
from ..processors.controller import controller_target
from ..sources.pico import source_worker
from ..sources.pnlink import source_worker as pn_source_worker
from .buffers import SharedLatest, StopSignal
from .policy import RuntimePolicy
from .workers import body_worker, hand_worker
from .performance import PerformanceLog
from .link_metrics import LinkMonitor


class LiveRuntime:
    def __init__(self, config, *, source_entry=source_worker, body_entry=body_worker, keyboard=True):
        self.config = config
        if source_entry is source_worker and config.source_kind == "pnlink":
            source_entry = pn_source_worker
        self.performance = PerformanceLog.from_config("runtime", config)
        self.link_monitor = LinkMonitor()
        context = mp.get_context("spawn")
        self.stop = StopSignal(context)
        self.inputs = {c: SharedLatest(context, notify=c == "body") for c in CHANNELS}
        self.prepared = {c: SharedLatest(context) for c in CHANNELS}
        self.results = {c: SharedLatest(context) for c in CHANNELS}
        self.events = context.Queue(maxsize=config.event_capacity)
        self.source_commands = context.Queue(maxsize=config.event_capacity)
        self.keys = queue.Queue(maxsize=config.event_capacity)
        self.status = {name: SharedLatest(context) for name in ("source", *CHANNELS)}
        source_args = (config, self.inputs, self.events, self.stop, self.status["source"], self.source_commands)
        self.processes = {
            "source": context.Process(target=source_entry, name=f"rp-{config.source_kind}-source",
                                       args=source_args),
            "body": context.Process(target=body_entry, name="rp-body",
                                    args=(config, self.inputs["body"], self.prepared["body"],
                                          self.results["body"], self.stop, self.status["body"])),
        }
        for side in ("left", "right"):
            self.processes[side] = context.Process(
                target=hand_worker, name=f"rp-{side}-hand",
                args=(config, side, self.inputs[side], self.prepared[side],
                      self.results[side], self.stop, self.status[side]))
        self.threads = []
        if keyboard:
            self.threads.append(threading.Thread(target=keyboard_worker, name="rp-keyboard", daemon=True,
                                                 args=(self.keys, self.stop)))
        if config.dj06["enabled"]:
            self.threads.append(threading.Thread(target=dj06_worker, name="rp-dj06", daemon=True,
                                                 args=(config.dj06, self.keys, self.stop)))
        if config.gamepad["enabled"]:
            self.threads.append(threading.Thread(target=gamepad_worker, name="rp-gamepad", daemon=True,
                                                 args=(config.gamepad, self.keys, self.stop)))
        self.ros = RosOutput(config, self.stop) if config.ros_enabled else None
        self.recording = RecordingClient(config.recording) if config.ros_enabled and config.recording["enabled"] else None
        self.policy = RuntimePolicy(config.preview.stand,
                                    {s: controller_target((0, 0), config.controller[s]) for s in ("left", "right")},
                                    config.timeout_ns, config.transition_ns, initial_enabled=config.initial_e,
                                    lease_ns=config.lease_ns,
                                    stand_preserve_xy_yaw=config.stand_preserve_xy_yaw,
                                    follow_align_xy_yaw=config.follow_align_xy_yaw)
        self.ready = set()
        self.errors = {}
        self.started_ns = 0
        self.closed = False
        self.cleanup_notes = []
        self._last_health = {}
        self._stop_reported = False
        self.hardware_controls_enabled = not config.hardware_gate
        self._hardware_follow_ready_ns = 0

    def _hardware_event_blocked(self, event, now_ns):
        if event.source == "keyboard" or self.hardware_controls_enabled:
            if event.action == "RECORD_START" and now_ns < self._hardware_follow_ready_ns:
                return True
            return False
        if event.action == "STOP":
            return False
        if event.action == "X" and self.policy.mode != "stand":
            return False
        if event.action == "RECORD_STOP" and self.recording is not None:
            if self.recording.snapshot()["state"] in ("starting", "recording"):
                return False
        if event.action == "RECORD_START" and now_ns < self._hardware_follow_ready_ns:
            return True
        return True

    def start(self):
        self.started_ns = time.monotonic_ns()
        print_controls(self.config)
        try:
            for process in self.processes.values():
                process.start()
                print(f"[worker] name={process.name} pid={process.pid} started", flush=True)
            for thread in self.threads:
                thread.start()
            if self.ros:
                self.ros.start()
            if self.recording:
                self.recording.start()
        except BaseException:
            self.close()
            raise

    def _health(self, now):
        for name, status in self.status.items():
            update = status.get()
            if update is not None:
                kind, message = update
                if kind == "ready":
                    if name not in self.ready:
                        print(f"[worker] name={name} ready: {message}", flush=True)
                    self.ready.add(name)
                else:
                    self.errors[name] = message
            process = self.processes[name]
            if process.exitcode is not None:
                self.errors.setdefault(name, f"worker exited ({process.exitcode})")
        for name in self.processes:
            if name not in self.ready:
                if name in self.errors:
                    raise RuntimeError(f"{name} startup failed: {self.errors[name]}")
                if now-self.started_ns > self.config.startup_timeout_s * 1e9:
                    raise TimeoutError(f"{name} startup timed out")

    def tick(self):
        self.performance.sample("tick")
        now = time.monotonic_ns()
        if self.stop.is_set():
            self.policy.stopping, self.policy.enabled = True, False
            return self.policy.decide(now).snapshot
        self._health(now)
        failures = {}
        if "source" in self.errors:
            failures.update({c: self.errors["source"] for c in CHANNELS})
        failures.update({c: self.errors[c] for c in CHANNELS if c in self.errors})
        inputs = {c: self.inputs[c].get() for c in CHANNELS}
        candidates = {c: self.results[c].get() for c in CHANNELS}
        human = self.prepared["body"].get()
        hands = {side: self.prepared[side].get() for side in ("left", "right")}
        # Sample time after copying mailboxes: a concurrently arriving frame
        # must not appear to come from the future and latch a false outage.
        now = time.monotonic_ns()
        self.policy.observe(inputs, candidates, failures, now, human=human, hands=hands)
        pending = []
        for events in (self.events, self.keys):
            for _ in range(self.config.event_capacity):
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                pending.append(event)
        recording_stop = any(
            event.action == "RECORD_STOP" and not self._hardware_event_blocked(event, time.monotonic_ns())
            for event in pending
        )
        for event in sorted(pending, key=lambda e: (e.created_ns, e.source, e.sequence)):
            before = f"mode={self.policy.mode} E={self.policy.enabled}"
            recording_request = ""
            if event.source == "keyboard" and event.action in ("HW_LOCK", "HW_UNLOCK"):
                self.hardware_controls_enabled = event.action == "HW_UNLOCK"
                result = "hardware controls unlocked" if self.hardware_controls_enabled else "hardware controls locked"
            elif self._hardware_event_blocked(event, now):
                result = (
                    "ignored: follow transition in progress"
                    if event.action == "RECORD_START" and now < self._hardware_follow_ready_ns
                    else "ignored: hardware controls locked"
                )
            else:
                result = self.policy.event(event, now)
                if event.action == "A" and self.policy.mode == "follow" and result == "applied":
                    self._hardware_follow_ready_ns = now + max(self.config.transition_ns.values()) + 300_000_000
            if result == "show-controls":
                print_controls(self.config)
                result = "shown"
            elif result == "recording-command":
                if event.action == "RECORD_START" and recording_stop:
                    result = "ignored: recording stop takes priority in this control batch"
                elif self.recording is None:
                    result = "ignored: recording disabled (--recording required)"
                else:
                    method = (self.recording.start_recording if event.action == "RECORD_START"
                              else self.recording.stop_recording)
                    accepted = method()
                    state = self.recording.snapshot()
                    if accepted and event.action == "RECORD_START":
                        recording_request = f" request_id={state['request_id']}"
                    result = ("recording request queued" if accepted else
                              f"recording request ignored: state={state['state']} pending={state['pending'] or '-'}")
                    if state["error"]:
                        result += f"; {state['error']}"
            if result == "source-command":
                if self.config.source_kind != "pnlink":
                    result = "ignored: PN command requires a PN source"
                else:
                    try:
                        self.source_commands.put_nowait(event.action.lower())
                        result = "queued to PN source"
                    except queue.Full:
                        result = "PN command queue overflow; stopping"
                        self.request_stop()
            lanes = []
            for c in CHANNELS:
                reason = (self.policy.failures.get(c) or
                          ("no-fresh-target" if not self.policy.fresh(c, now) else
                           "requires-A" if self.policy.rearm[c] else "armed"))
                lanes.append(f"{c}={reason}")
            print(colored(f"[control] source={event.source} seq={event.sequence} action={event.action} "
                  f"result={result} {before} -> mode={self.policy.mode} E={self.policy.enabled}; "
                  + " ".join(lanes) + recording_request,
                  "1;33" if "ignored" in result or "rejected" in result else "1;36"), flush=True)
        if self.stop.is_set() or self.policy.stopping:
            self.policy.stopping, self.policy.enabled = True, False
            self.stop.set()
        decision = self.policy.decide(now, include_preview=False)
        if self.ros:
            started = time.monotonic_ns()
            self.ros.publish_once(decision)
            self.performance.sample("publish", duration_ns=time.monotonic_ns()-started)
        for c, description in zip(CHANNELS, decision.snapshot.status[1:]):
            if self._last_health.get(c) != description:
                print(f"[state] {description}", flush=True)
                self._last_health[c] = description
        diagnostics = []
        for c in CHANNELS:
            frame, candidate = self.policy.inputs.get(c), self.policy.candidates.get(c)
            if frame and frame.reason:
                diagnostics.append(f"{c}: {frame.reason}")
            if candidate and candidate.error:
                diagnostics.append(f"{c}: {candidate.error}")
        if self.ros:
            diagnostics.append("ROS sent: " + ", ".join(f"{c}={self.ros.sent[c]}" for c in CHANNELS))
        else:
            diagnostics.append("ROS target publishing disabled (all ROS outputs disabled)")
        diagnostics.extend(self.recording.diagnostics() if self.recording else
                           ("recording: disabled (--recording required)",))
        snapshot = replace(decision.snapshot, preview=self.policy.preview(now),
                           status=(*decision.snapshot.status, *dict.fromkeys(diagnostics)),
                           links=self.link_monitor.snapshot(self.policy, decision, self.ros, time.monotonic_ns()))
        self.performance.report()
        return snapshot

    def request_stop(self):
        if not self._stop_reported:
            print("[control] action=STOP result=publication-revoked; shutting down", flush=True)
            self._stop_reported = True
        self.stop.set()

    def close(self):
        if self.closed:
            return
        self.request_stop()
        self.closed = True
        errors = []
        if self.ros:
            try:
                self.ros.close()
            except Exception as exc:
                errors.append(str(exc))
        if self.recording:
            try:
                self.recording.close()
            except Exception as exc:
                errors.append(str(exc))
        for thread in self.threads:
            if thread.ident is not None:
                thread.join(self.config.shutdown_timeout_s)
                if thread.is_alive():
                    errors.append(f"{thread.name} did not stop")
        for process in self.processes.values():
            if process.pid is None:
                continue
            process.join(self.config.shutdown_timeout_s)
            if process.is_alive():
                self.cleanup_notes.append(f"{process.name}: forced shutdown after timeout")
                process.terminate()
                process.join(self.config.terminate_timeout_s)
            if process.is_alive():
                process.kill()
                process.join(self.config.terminate_timeout_s)
            if process.is_alive():
                errors.append(f"{process.name} could not be reaped")
        for channel in (self.events, self.source_commands):
            channel.cancel_join_thread()
            channel.close()
        for message in self.cleanup_notes:
            print(message, flush=True)
        if errors:
            raise RuntimeError("; ".join(errors))
