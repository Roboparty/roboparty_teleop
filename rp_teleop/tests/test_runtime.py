"""Behavioral checks for independent lanes, rearming, ordering and cleanup."""

from dataclasses import replace
import multiprocessing as mp
from pathlib import Path
import queue
import time

import pytest

from rp_teleop.contracts.frames import CHANNELS, ControlEvent, SourceFrame, TargetCandidate
from rp_teleop.contracts.targets import HandTarget
from rp_teleop.live_config import LiveConfig, controller_settings
from rp_teleop.outputs.ros2 import body_values, hand_values, eligible
from rp_teleop.processors.controller import controller_target
from rp_teleop.processors.human import PicoHumanPreprocessor
from rp_teleop.runtime.buffers import SharedLatest
from rp_teleop.runtime.live import LiveRuntime
from rp_teleop.runtime.policy import RuntimePolicy
from rp_teleop.sources.pico import PicoAdapter, canonical_pose

CONFIG = Path(__file__).resolve().parents[1] / "configs/teleop/pico.yaml"


def settings():
    return LiveConfig.load(CONFIG)


def samples(config, now, sequence=1, generation=1):
    frames, candidates = {}, {}
    for c in CHANNELS:
        values = tuple([0, 0, 1, 1, 0, 0, 0] * 24) if c == "body" else (0.5, 0.0)
        frames[c] = SourceFrame(c, sequence, generation, now, sequence, values)
        target = config.preview.stand if c == "body" else HandTarget((8000, 5000, 5000, 5000, 5000, 5000))
        candidates[c] = TargetCandidate(frames[c], now, target)
    return frames, candidates


def policy(config):
    return RuntimePolicy(config.preview.stand, {s: controller_target((0, 0), config.controller[s]) for s in ("left", "right")},
                         config.timeout_ns, dict.fromkeys(CHANNELS, 0), initial_enabled=config.initial_e)


def event(p, action, now, sequence):
    p.event(ControlEvent(action, "test", sequence, now), now)


def test_outage_recovery_requires_new_a_and_is_independent():
    config, now = settings(), 1_000_000_000
    p = policy(config)
    assert not any(p.decide(now).allowed)
    event(p, "A", now, 1)
    event(p, "E", now, 2)
    assert not any(p.decide(now).allowed)
    frames, candidates = samples(config, now+1)
    p.observe(frames, candidates, {}, now+1)
    assert not any(p.decide(now+1).allowed)  # A before input never arms future frames.
    event(p, "A", now+2, 3)
    assert all(p.decide(now+2).allowed)
    later = now+max(config.timeout_ns.values())+100_000_000
    newer, results = samples(config, later, 2)
    newer["left"], results["left"] = frames["left"], candidates["left"]
    p.observe(newer, results, {}, later)
    assert p.decide(later).allowed == (True, False, True)
    recovery, results = samples(config, later+1, 3)
    recovery["left"] = replace(recovery["left"], generation=2, values=(0.8, 0))
    results["left"] = TargetCandidate(recovery["left"], later+1, HandTarget((8000,)*6))
    p.observe(recovery, results, {}, later+1)
    decision = p.decide(later+1)
    assert decision.snapshot.left_hand.counts == (8000, 5000, 5000, 5000, 5000, 5000)
    assert p.candidates["left"].target.counts == (8000,)*6
    assert decision.allowed == (True, False, True)
    event(p, "E", later+2, 4)
    event(p, "E", later+3, 5)
    assert p.decide(later+3).allowed == (True, False, True)
    event(p, "A", later+4, 6)
    assert all(p.decide(later+4).allowed)
    assert p.decide(later+4).snapshot.left_hand.counts == (8000,)*6
    event(p, "STOP", later+5, 7)
    event(p, "E", later+6, 8)
    assert not any(p.decide(later+6).allowed)


def test_explicit_controller_disconnect_is_reported_as_a_real_fault():
    config, now = settings(), 1_000_000_000
    p = policy(config)
    frames, candidates = samples(config, now)
    p.observe(frames, candidates, {}, now)
    disconnected = SourceFrame("left", 2, 2, now + 1, 0, (), False, "Controller disconnected")
    p.observe(
        {**frames, "left": disconnected},
        {**candidates, "left": TargetCandidate(disconnected, now + 1, None, "Controller disconnected")},
        {}, now + 1,
    )
    status = p.decide(now + 1).snapshot.status
    assert "left: waiting/stale; Controller disconnected" in status


@pytest.mark.parametrize("publish", (False, True))
def test_initial_e_and_manual_toggle_are_independent_of_follow_mode(publish):
    config, now = settings(), 1_000_000_000
    p = policy(replace(config, initial_e=publish))
    assert all(p.decide(now).allowed) is publish  # E permits local stand immediately.
    event(p, "A", now, 1)
    assert p.enabled is publish
    assert not any(p.decide(now).allowed)  # Follow still needs fresh input and A.
    frames, candidates = samples(config, now + 1)
    p.observe(frames, candidates, {}, now + 1)
    assert not any(p.decide(now + 1).allowed)
    event(p, "A", now + 2, 2)
    assert p.enabled is publish
    assert all(p.decide(now + 2).allowed) is publish
    event(p, "X", now + 3, 3)
    assert all(p.decide(now + 3).allowed) is publish
    event(p, "E", now + 4, 4)
    event(p, "A", now + 5, 5)
    assert p.enabled is not publish  # A never changes E, with or without --publish.
    assert all(p.decide(now + 5).allowed) is not publish
    event(p, "E", now + 6, 6)
    assert all(p.decide(now + 6).allowed) is publish


def test_old_results_generation_switches_and_event_deduplication():
    config, now = settings(), 1_000_000_000
    p = policy(config)
    frames, candidates = samples(config, now)
    p.observe(frames, candidates, {}, now)
    event(p, "A", now, 1)
    event(p, "E", now, 2)
    event(p, "E", now, 2)
    assert all(p.decide(now).allowed)
    later = now+max(config.timeout_ns.values())+100_000_000
    newer, _ = samples(config, later, 2)
    candidates["body"] = replace(candidates["body"], completed_ns=later)
    p.observe(newer, candidates, {}, later)
    assert not any(p.decide(later).allowed)  # Completion does not renew source freshness.
    _, new_candidates = samples(config, later, 2)
    newer["body"] = replace(newer["body"], generation=2)
    p.observe(newer, new_candidates, {}, later)
    event(p, "A", later, 3)
    assert p.decide(later).allowed == (False, True, True)
    event(p, "X", later, 4)
    assert all(p.decide(later).allowed)  # Local stand is independent of tracking.
    decision = p.decide(later)
    assert not eligible(decision, 0, later+100_000_001)


def sdk_snapshot(stamp=1, trigger=0.0):
    state = dict(trigger=trigger, grip=0.0, pose=[0, 1, 0, 0, 0, 0, 1],
                 primary_button=False, secondary_button=False, axis_click=False)
    return {"timestamp_ns": stamp,
            "body": {"available": True, "timestamp_ns": stamp, "poses": [[0, 1, 0, 0, 0, 0, 1]]*24},
            "controllers": {"left": dict(state), "right": dict(state)}}


def test_source_clock_evidence_and_control_events_survive_latest_overwrites():
    context = mp.get_context("spawn")
    boxes = {c: SharedLatest(context) for c in CHANNELS}
    events, stop = queue.Queue(), context.Event()
    adapter = PicoAdapter(boxes, events, stop, settings())
    now = 1_000_000_000
    snapshot = sdk_snapshot()
    adapter.handle(snapshot, now)
    left = boxes["left"].get()
    snapshot["timestamp_ns"] = 2
    snapshot["body"]["timestamp_ns"] = 2
    adapter.handle(snapshot, now+10)
    assert boxes["left"].get() == left  # Head/body ticks cannot refresh a cached controller.
    assert boxes["body"].get().received_ns == now+10
    snapshot["controllers"]["left"]["timestamp_ns"] = 1
    adapter.handle(snapshot, now+20)
    snapshot["controllers"]["left"]["timestamp_ns"] = 2
    adapter.handle(snapshot, now+30)
    assert boxes["left"].get().received_ns == now+30  # Constant analogue data with real clock is fresh.
    snapshot["body"]["available"] = False
    for i in range(60):
        snapshot["controllers"]["right"]["primary_button"] = bool(i % 2)
        adapter.handle(snapshot, now+100+i)
    commands = [events.get_nowait() for _ in range(30)]
    assert all(e.action == "A" for e in commands)
    assert [e.sequence for e in commands] == list(range(1, 31))
    assert not boxes["body"].get().valid
    assert boxes["right"].get().valid
    pose = canonical_pose((1, 2, 3, 0, 0, 0, 1))
    assert pose[:3] == (1, -3, 2)
    assert sum(v*v for v in pose[3:]) == pytest.approx(1)


def test_controller_mapping():
    config = settings()
    assert controller_target((0, 0), config.controller["left"]).counts == (8000, 0, 0, 0, 0, 0)
    assert controller_target((0, 1), config.controller["left"]).counts == (8000, 8000, 8000, 0, 0, 0)
    assert controller_target((0.6, 0), config.controller["right"]).counts == (8000, 6000, 6000, 6000, 6000, 6000)


def test_ros_command_layout():
    body = settings().preview.stand
    reversed_body = replace(body, joint_names=body.joint_names[::-1], positions=body.positions[::-1])
    assert len(body_values(body)) == 35
    assert body_values(body) == body_values(reversed_body)
    assert hand_values(HandTarget((8000, 1234.4, 0, 0, 0, 0))) == [8000, 1234, 0, 0, 0, 0]


def test_mailbox_latest_and_bounded_lock_wait():
    box = SharedLatest(mp.get_context("spawn"))
    for i in range(100):
        assert box.put(i)
    assert box.get() == 99
    box._lock.acquire()
    try:
        start = time.monotonic()
        assert box.get() is None
        assert not box.put(100)
        assert time.monotonic()-start < 0.1
    finally:
        box._lock.release()


def idle_source(config, inputs, events, stop, status, commands):
    status.put(("ready", "test source"))
    stop.wait()


def slow_body(config, source, prepared_output, results, stop, status):
    prepare = PicoHumanPreprocessor(config.body).process
    status.put(("ready", "test body"))
    while not stop.wait(.01):
        frame = source.get()
        if frame and frame.valid:
            prepared = prepare(frame)
            prepared_output.put(prepared)
            if stop.wait(.4):
                break
            results.put(TargetCandidate(prepared.frame, time.monotonic_ns(), config.preview.stand))


def failed_body(config, source, prepared_output, results, stop, status):
    status.put(("error", "test initialization failure"))


@pytest.mark.parametrize("source", ["dj06", "gamepad"])
def test_pn_controls_route_in_order_and_calibration_requires_stand(monkeypatch, capsys, source):
    config = LiveConfig.load(CONFIG.with_name("pnlink.yaml"))
    runtime = LiveRuntime(replace(config, ros_enabled=False, performance_log=False), keyboard=False)
    monkeypatch.setattr(runtime, "_health", lambda now: None)
    # Use a synchronous mailbox to inspect dispatch without a real SDK or feeder thread.
    runtime.source_commands.close()
    commands = queue.Queue()
    monkeypatch.setattr(runtime, "source_commands", commands)
    now = time.monotonic_ns()
    try:
        for sequence, action in enumerate(("N", "A", "C", "X", "C"), 1):
            runtime.keys.put(ControlEvent(action, source, sequence, now + sequence))
        runtime.tick()
        assert [commands.get_nowait(), commands.get_nowait()] == ["n", "c"]
        assert commands.empty() and runtime.policy.mode == "stand"
        logs = capsys.readouterr().out
        assert "rejected: calibration requires stand mode" in logs
        # Duplicate calibration must not be queued again; keyboard follows the same guard.
        runtime.keys.put(ControlEvent("C", source, 5, now + 5))
        runtime.keys.put(ControlEvent("A", "keyboard", 1, now + 6))
        runtime.keys.put(ControlEvent("C", "keyboard", 2, now + 7))
        runtime.tick()
        assert commands.empty()
        for sequence, enabled in enumerate((True, False, True, False), 6):
            runtime.keys.put(ControlEvent("E", "keyboard", sequence, now + sequence + 10))
            runtime.tick()
            assert runtime.policy.enabled is enabled
        runtime.keys.put(ControlEvent("STOP", "keyboard", 10, now + 30))
        runtime.keys.put(ControlEvent("N", source, 10, now + 31))
        runtime.tick()
        assert runtime.stop.is_set() and commands.empty()
    finally:
        monkeypatch.undo()
        runtime.close()


def test_spawn_runtime_slow_body_does_not_block_hands_or_exit(capsys):
    config = settings()
    controller = {s: {**config.controller[s], "scale": scale} for s, scale in (("left", 0.4), ("right", 0.8))}
    runtime = LiveRuntime(replace(config, controller=controller, ros_enabled=False), source_entry=idle_source, body_entry=slow_body, keyboard=False)
    runtime.start()
    try:
        deadline = time.monotonic()+8
        sequence = 0
        while time.monotonic() < deadline:
            now = time.monotonic_ns()
            sequence += 1
            frames, _ = samples(runtime.config, now, sequence)
            for c in CHANNELS:
                runtime.inputs[c].put(frames[c])
            runtime.tick()
            if (runtime.ready == {"source", "body", "left", "right"}
                    and runtime.prepared["body"].get() is not None
                    and runtime.policy.fresh("left", time.monotonic_ns())
                    and runtime.policy.fresh("right", time.monotonic_ns())):
                break
            time.sleep(0.01)
        else:
            pytest.fail("Workers did not become ready")
        assert runtime.results["left"].get().target.counts[1] == 2000
        assert runtime.results["right"].get().target.counts[1] == 4000
        snapshot = runtime.tick()
        assert snapshot.preview.human is not None
        assert runtime.prepared["body"].get().frame.sequence <= sequence
        now = time.monotonic_ns()
        runtime.keys.put(ControlEvent("A", "test", 1, now))
        runtime.keys.put(ControlEvent("E", "test", 2, now))
        start = time.monotonic()
        runtime.tick()
        assert time.monotonic()-start < 0.1
        assert runtime.policy.mode == "follow" and runtime.policy.enabled
        logs = capsys.readouterr().out
        assert "action=A result=applied" in logs
        runtime.processes["body"].terminate()
        runtime.processes["body"].join(2)
        runtime.tick()
        assert "body" in runtime.policy.failures
        assert "left" not in runtime.policy.failures
        runtime.processes["left"].terminate()
        runtime.processes["left"].join(2)
        frames, _ = samples(runtime.config, time.monotonic_ns(), sequence+1)
        runtime.inputs["right"].put(frames["right"])
        deadline = time.monotonic()+1
        while time.monotonic() < deadline:
            runtime.tick()
            if runtime.policy.fresh("right", time.monotonic_ns()):
                break
            time.sleep(0.005)
        assert "left" in runtime.policy.failures
        assert runtime.policy.fresh("right", time.monotonic_ns())
        runtime.request_stop()
        runtime.tick()
    finally:
        runtime.close()
    assert all(not p.is_alive() for p in runtime.processes.values())
    assert all(not t.is_alive() for t in runtime.threads)
    assert runtime.stop.is_set()
    assert "action=STOP result=publication-revoked" in capsys.readouterr().out


def test_startup_failure_is_reported_and_all_workers_reaped():
    runtime = LiveRuntime(replace(settings(), ros_enabled=False), source_entry=idle_source, body_entry=failed_body, keyboard=False)
    runtime.start()
    try:
        deadline = time.monotonic()+8
        with pytest.raises(RuntimeError, match="body startup failed"):
            while time.monotonic() < deadline:
                runtime.tick()
                time.sleep(0.01)
            pytest.fail("Startup failure was not surfaced")
    finally:
        runtime.close()
    assert all(not p.is_alive() for p in runtime.processes.values())


def test_transition_holds_and_restarts_from_last_output():
    from rp_teleop.runtime.selection import TargetSelector
    now = 1_000_000_000
    selector = TargetSelector(HandTarget((0,)*6), 300_000_000)
    end = HandTarget((10000,)*6)
    assert selector.select(end, "follow", now).counts == (0,)*6
    assert selector.select(end, "follow", now+150_000_000).counts == (5000,)*6
    assert selector.select(None, None, now+200_000_000).counts == (5000,)*6
    assert selector.select(end, "follow", now+300_000_000).counts == (5000,)*6
    assert selector.select(end, "follow", now+600_000_000).counts == (10000,)*6


def test_delayed_a_cannot_arm_a_later_generation():
    config, now = settings(), 1_000_000_000
    p = policy(config)
    frames, candidates = samples(config, now)
    p.observe(frames, candidates, {}, now)
    event(p, "A", now, 1)
    event(p, "E", now, 2)
    frames, candidates = samples(config, now+100, 2, 2)
    p.observe(frames, candidates, {}, now+100)
    p.event(ControlEvent("A", "test", 3, now+50), now+100)
    assert not any(p.decide(now+100).allowed)


def test_real_gmr_consumes_prepared_pose_and_fk_matches_target(monkeypatch):
    import numpy as np
    pytest.importorskip("mujoco")
    pytest.importorskip("mink")
    import importlib.util
    if importlib.util.find_spec("general_motion_retargeting") is None:
        pytest.skip("Optional GMR extra is not installed")
    from rp_teleop.processors.body import create_body_processor
    config = settings()
    processor = create_body_processor(config)
    frames, _ = samples(config, time.monotonic_ns())
    preprocessor = PicoHumanPreprocessor(config.body)
    prepared = preprocessor.process(frames["body"])
    retarget = processor.solver.retarget

    def checked_retarget(poses):
        for name, position, orientation in zip(prepared.points.names, prepared.points.positions,
                                                prepared.orientations):
            np.testing.assert_allclose(poses[name][0], position)
            np.testing.assert_allclose(poses[name][1], orientation)
        return retarget(poses)

    monkeypatch.setattr(processor.solver, "retarget", checked_retarget)
    candidate = processor.process(prepared)
    target = candidate.target
    assert candidate.scaled is not None and "Pelvis" in candidate.scaled.names
    assert len(body_values(target)) == 35
    assert target.joint_names == config.preview.stand.joint_names
    model, mj = processor.solver.model, processor.output.mujoco
    data = mj.MjData(model)
    data.qpos[:7] = (*target.root_position, *target.root_wxyz)
    for name, angle in zip(target.joint_names, target.positions):
        data.qpos[model.joint(name).qposadr[0]] = angle
    mj.mj_forward(model, data)
    for name, position in zip(candidate.robot_fk.names, candidate.robot_fk.positions):
        np.testing.assert_allclose(position, data.body(name).xpos, atol=1e-8)
    prepared = preprocessor.process(replace(frames["body"], sequence=2, generation=2))
    target2 = processor.process(prepared).target
    assert len(target2.positions) == 28


@pytest.mark.parametrize("profile", ("pico.yaml", "pico_skeleton.yaml"))
def test_getter_buttons_work_without_callbacks_and_do_not_duplicate_commands(capsys, profile):
    from types import SimpleNamespace
    from rp_teleop.runtime.buffers import Latest, StopSignal
    config = LiveConfig.load(CONFIG.with_name(profile))
    sdk = SimpleNamespace(a=0.0, x=False, b=False, y=False)
    sdk.get_A_button = lambda: sdk.a
    sdk.get_X_button = lambda: sdk.x
    sdk.get_B_button = lambda: sdk.b
    sdk.get_Y_button = lambda: sdk.y
    events = queue.Queue()
    adapter = PicoAdapter({c: Latest() for c in CHANNELS}, events, StopSignal(mp.get_context("spawn")), config)
    adapter.poll_buttons(sdk)
    sdk.a = 1.0
    adapter.poll_buttons(sdk)
    adapter.poll_buttons(sdk)
    command = events.get_nowait()
    assert command.action == "A"
    p = policy(config)
    p.event(command, time.monotonic_ns())
    assert p.mode == "follow"
    sdk.x = True
    adapter.poll_buttons(sdk)
    command = events.get_nowait()
    assert command.action == "X"
    p.event(command, time.monotonic_ns())
    assert p.mode == "stand"
    sdk.b = True
    adapter.poll_buttons(sdk)
    assert events.get_nowait().action == "RECORD_START"
    sdk.y = True
    adapter.poll_buttons(sdk)
    assert events.get_nowait().action == "RECORD_STOP"
    # A stale callback must not synthesize release followed by a second press.
    adapter.handle(sdk_snapshot())
    adapter.poll_buttons(sdk)
    assert events.empty()
    assert "action=A" in capsys.readouterr().out


def test_callback_recording_buttons_require_release_after_initial_hold():
    from rp_teleop.runtime.buffers import Latest, StopSignal
    events = queue.Queue()
    adapter = PicoAdapter({c: Latest() for c in CHANNELS}, events,
                          StopSignal(mp.get_context("spawn")), settings())
    snapshot = sdk_snapshot()
    for state in snapshot["controllers"].values():
        state["secondary_button"] = True
    adapter.handle(snapshot)
    assert events.empty()
    for state in snapshot["controllers"].values():
        state["secondary_button"] = False
    adapter.handle(snapshot)
    snapshot["controllers"]["right"]["secondary_button"] = True
    adapter.handle(snapshot)
    adapter.handle(snapshot)
    snapshot["controllers"]["left"]["secondary_button"] = True
    adapter.handle(snapshot)
    adapter.handle(snapshot)
    assert [events.get_nowait().action, events.get_nowait().action] == ["RECORD_START", "RECORD_STOP"]
    assert events.empty()


def test_callback_controls_survive_malformed_body_and_initial_hold():
    from rp_teleop.runtime.buffers import Latest, StopSignal
    events = queue.Queue()
    adapter = PicoAdapter({c: Latest() for c in CHANNELS}, events, StopSignal(mp.get_context("spawn")), settings())
    snapshot = sdk_snapshot()
    snapshot["body"] = None
    snapshot["controllers"]["right"]["primary_button"] = True
    adapter.handle(snapshot)
    assert events.empty()
    snapshot["controllers"]["right"]["primary_button"] = False
    adapter.handle(snapshot)
    snapshot["controllers"]["right"]["primary_button"] = True
    adapter.handle(snapshot)
    assert events.get_nowait().action == "A"


def test_side_overrides_and_runtime_settings(tmp_path):
    import yaml
    config = settings()
    common = dict(config.controller["left"])
    resolved = controller_settings({**common, "left": {"scale": 0.4, "open": [0.2, 0, 0, 0, 0, 0]}, "right": {"scale": 0.8}})
    assert controller_target((1, 0), resolved["left"]).counts[1] == 4000
    assert controller_target((1, 0), resolved["right"]).counts[1] == 8000
    runtime = LiveRuntime(replace(config, controller=resolved, lease_ns=250_000_000), keyboard=False)
    try:
        assert runtime.policy.defaults["left"].counts[0] == 2000
        assert runtime.policy.defaults["right"].counts[0] == 8000
        assert runtime.policy.decide(10).lease_ns == 250_000_010
    finally:
        runtime.close()
    with pytest.raises(ValueError):
        controller_settings({**common, "left": {"scle": 0.4}})
    doc = yaml.safe_load(CONFIG.read_text())
    for key in ("robot", "hands", "body", "controller", "dj06", "gamepad", "recording"):
        doc[key] = str((CONFIG.parent / doc[key]).resolve())
    if "dexpilot" in doc:
        doc["dexpilot"] = str((CONFIG.parent / doc["dexpilot"]).resolve())
    for key, value in (("event_queue_capacity", 2.5), ("tick_hz", 0), ("output_lease_ms", 1),
                       ("shutdown_timeout_s", -1), ("worker_poll_ms", float("nan"))):
        changed = {**doc, "runtime": {**doc["runtime"], key: value}}
        path = tmp_path / "invalid.yaml"
        path.write_text(yaml.safe_dump(changed))
        with pytest.raises(ValueError):
            LiveConfig.load(path)


def test_spatial_switches_hold_xy_yaw_and_recovery_waits_for_a():
    import math
    from rp_teleop.runtime.selection import yaw, yaw_quat
    config = settings()
    p = RuntimePolicy(config.preview.stand,
                      {s: controller_target((0, 0), config.controller[s]) for s in ("left", "right")},
                      dict.fromkeys(CHANNELS, 5_000_000_000), dict.fromkeys(CHANNELS, 1_000_000_000))
    start = 1_000_000_000
    sequence = 0
    preprocessor = PicoHumanPreprocessor(config.body)

    def feed(now, x=10, y=20, angle=1.0, generation=1):
        nonlocal sequence
        sequence += 1
        frames, candidates = samples(config, now, sequence, generation)
        positions = list(config.preview.stand.positions)
        positions[config.preview.stand.joint_names.index("left_elbow_joint")] += .2
        target = replace(config.preview.stand, positions=positions,
                         root_position=(x, y, 1.0), root_wxyz=yaw_quat(angle))
        candidates["body"] = replace(candidates["body"], target=target)
        p.observe(frames, candidates, {}, now, human=preprocessor.process(frames["body"]))

    feed(start)
    waiting = p.decide(start).snapshot
    assert waiting.body == config.preview.stand
    assert p.fresh("body", start) and waiting.preview.human is not None
    event(p, "A", start+1, 1)
    event(p, "E", start+1, 2)
    first = p.decide(start+1).snapshot.body
    assert first == config.preview.stand
    feed(start+500_000_001, x=11, angle=1.5)
    halfway = p.decide(start+500_000_001).snapshot.body
    assert halfway.root_position[:2] == pytest.approx((math.cos(1)/2, -math.sin(1)/2))
    assert yaw(halfway.root_wxyz) == pytest.approx(0.25)
    feed(start+1_000_000_001, x=11, angle=1.5)
    moving = p.decide(start+1_000_000_001).snapshot.body
    assert yaw(moving.root_wxyz) == pytest.approx(0.5)
    assert moving.positions != config.preview.stand.positions
    event(p, "A", start+1_000_000_002, 3)
    assert p.decide(start+1_000_000_002).snapshot.body == moving

    event(p, "X", start+1_000_000_003, 4)
    p.decide(start+1_000_000_003)
    stood = p.decide(start+2_000_000_003).snapshot.body
    assert stood.root_position[:2] == pytest.approx(moving.root_position[:2])
    assert stood.root_position[2] == config.preview.stand.root_position[2]
    assert yaw(stood.root_wxyz) == pytest.approx(0.5)
    assert stood.positions == config.preview.stand.positions

    # Entering A aligns a completely different human location to the held target.
    feed(start+2_000_000_004, x=80, y=-40, angle=-2)
    event(p, "A", start+2_000_000_005, 5)
    assert p.decide(start+2_000_000_005).snapshot.body == stood
    held = p.decide(start+3_000_000_005).snapshot.body
    assert held.root_position[:2] == pytest.approx(stood.root_position[:2])
    assert yaw(held.root_wxyz) == pytest.approx(0.5)

    lost_time = start+8_000_000_000
    lost = p.decide(lost_time)
    assert lost.snapshot.body == held
    assert not p.fresh("body", lost_time) and lost.snapshot.preview.human is None
    assert not any(lost.allowed)
    feed(lost_time+1, x=-50, angle=2.5, generation=2)
    recovered = p.decide(lost_time+1)
    assert recovered.snapshot.body == held
    assert p.fresh("body", lost_time+1) and recovered.snapshot.preview.human is not None
    feed(lost_time+100_000_001, x=-49, angle=2.8, generation=2)
    recovered = p.decide(lost_time+100_000_001)
    assert recovered.snapshot.body == held
    event(p, "A", lost_time+100_000_004, 8)
    resumed = p.decide(lost_time+100_000_004)
    assert resumed.snapshot.body == held
    assert all(resumed.allowed)
    settled = p.decide(lost_time+1_100_000_004).snapshot.body
    assert settled.root_position[:2] == pytest.approx(held.root_position[:2])
    assert yaw(settled.root_wxyz) == pytest.approx(yaw(held.root_wxyz))
    from rp_teleop.runtime.selection import BodyAnchor
    tilted = replace(config.preview.stand, root_wxyz=(math.cos(.1), math.sin(.1), 0, 0))
    mapped = BodyAnchor.between(tilted, stood).body(tilted)
    w, x, y, z = mapped.root_wxyz
    assert math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y)) == pytest.approx(.2)
    assert yaw(mapped.root_wxyz) == pytest.approx(yaw(stood.root_wxyz))


def human_frame(sequence, *, angle=0, dz=0, generation=1):
    import math
    from rp_teleop.contracts.frames import BODY_NAMES
    from rp_teleop.runtime.selection import yaw_quat
    values = []
    for name in BODY_NAMES:
        offset = 1 if name == "Spine1" else 0
        z = .2 if name in ("Left_Foot", "Right_Foot") else 1.2
        values.extend((4+offset*math.cos(angle), 3+offset*math.sin(angle), z+dz, *yaw_quat(angle)))
    return SourceFrame("body", sequence, generation, 1_000_000_000+sequence*10_000_000,
                       sequence, tuple(values))


def test_human_calibration_counts_unique_frames_and_resets_on_reconnection():
    preprocessor = PicoHumanPreprocessor({"height_bootstrap_frames": 2})
    first = human_frame(1, angle=.8)
    prepared = preprocessor.process(first)
    assert prepared.root_position == pytest.approx((0, 0, 1))
    assert prepared.root_wxyz == pytest.approx((1, 0, 0, 0))
    for _ in range(5):
        assert preprocessor.process(first) == prepared
    second = preprocessor.process(human_frame(2, dz=.1))
    assert min(p[2] for p in second.points.positions) == pytest.approx(0)
    airborne = preprocessor.process(human_frame(3, dz=.5))
    assert min(p[2] for p in airborne.points.positions) == pytest.approx(.4)
    invalid = replace(human_frame(4, generation=2), valid=False, values=())
    assert preprocessor.process(invalid) is None
    reconnected = preprocessor.process(human_frame(5, dz=.5, generation=3))
    assert min(p[2] for p in reconnected.points.positions) == pytest.approx(0)


def test_live_human_updates_without_solver_and_keeps_floor_when_results_arrive():
    import math
    config = settings()
    p = policy(config)
    preprocessor = PicoHumanPreprocessor({"height_bootstrap_frames": 1})

    def feed(sequence, *, solve=False, **kwargs):
        frame = human_frame(sequence, **kwargs)
        prepared = preprocessor.process(frame)
        candidates = {}
        if solve:
            target = replace(config.preview.stand, root_position=prepared.root_position,
                             root_wxyz=prepared.root_wxyz)
            candidates["body"] = TargetCandidate(frame, frame.received_ns, target)
        p.observe({"body": frame}, candidates, {}, frame.received_ns, human=prepared)
        return frame.received_ns, p.decide(frame.received_ns).snapshot

    _, startup = feed(1)
    assert startup.preview.human is not None and startup.body == config.preview.stand
    stamp, solved = feed(2, solve=True, angle=.8, dz=.4)
    assert min(v[2] for v in solved.preview.human.positions) == pytest.approx(.4)
    event(p, "A", stamp, 1)
    selected = p.decide(stamp).snapshot
    assert selected.body.root_position[2] == pytest.approx(1.4)
    assert not p.enabled
    # A still-fresh solver result must not freeze the live skeleton at its older input.
    stamp, latest = feed(3, angle=1.0, dz=.6)
    assert latest.body == selected.body
    assert min(v[2] for v in latest.preview.human.positions) == pytest.approx(.6)
    points = dict(zip(latest.preview.human.names, latest.preview.human.positions))
    forward = tuple(a-b for a, b in zip(points["Spine1"], points["Pelvis"]))
    assert forward[:2] == pytest.approx((math.cos(.2), math.sin(.2)))
    _, caught_up = feed(4, solve=True, angle=1.0, dz=.6)
    assert caught_up.preview.human == latest.preview.human
    assert caught_up.body.root_position[2] == pytest.approx(1.6)
    stamp, recovered = feed(5, generation=2, dz=.6)
    assert recovered.preview.human is not None and recovered.body == caught_up.body
    stamp, waiting = feed(6, solve=True, generation=2, dz=.6)
    assert waiting.body == caught_up.body
    assert min(v[2] for v in waiting.preview.human.positions) == pytest.approx(0)
    expired = p.decide(stamp+config.timeout_ns["body"]+1).snapshot
    assert expired.preview.human is None and expired.body == caught_up.body
