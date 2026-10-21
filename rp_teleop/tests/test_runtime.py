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
                         config.timeout_ns, dict.fromkeys(CHANNELS, 0), output_enabled=True)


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
    later = now+300_000_000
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


def test_old_results_generation_switches_and_event_deduplication():
    config, now = settings(), 1_000_000_000
    p = policy(config)
    frames, candidates = samples(config, now)
    p.observe(frames, candidates, {}, now)
    event(p, "A", now, 1)
    event(p, "E", now, 2)
    event(p, "E", now, 2)
    assert all(p.decide(now).allowed)
    later = now+300_000_000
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


def test_controller_ros_layout_and_mailbox_lock_timeout():
    config = settings()
    assert controller_target((0, 0), config.controller["left"]).counts == (8000, 0, 0, 0, 0, 0)
    assert controller_target((0, 1), config.controller["left"]).counts == (8000, 8000, 8000, 0, 0, 0)
    assert controller_target((0.6, 0), config.controller["right"]).counts == (8000, 6000, 6000, 6000, 6000, 6000)
    body = config.preview.stand
    reversed_body = replace(body, joint_names=body.joint_names[::-1], positions=body.positions[::-1])
    assert len(body_values(body)) == 35
    assert body_values(body) == body_values(reversed_body)
    assert hand_values(HandTarget((8000, 1234.4, 0, 0, 0, 0))) == [8000, 1234, 0, 0, 0, 0]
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


def idle_source(config, inputs, events, stop, status):
    status.put(("ready", "test source"))
    stop.wait()


def slow_body(config, source, results, stop, status):
    status.put(("ready", "test body"))
    while not stop.wait(0.4):
        frame = source.get()
        if frame:
            results.put(TargetCandidate(frame, time.monotonic_ns(), config.preview.stand))


def failed_body(config, source, results, stop, status):
    status.put(("error", "test initialization failure"))


def test_spawn_runtime_slow_body_does_not_block_hands_or_exit(capsys):
    config = settings()
    controller = {s: {**config.controller[s], "scale": scale} for s, scale in (("left", 0.4), ("right", 0.8))}
    runtime = LiveRuntime(replace(config, controller=controller), source_entry=idle_source, body_entry=slow_body, keyboard=False)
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
            if runtime.ready == {"source", "body", "left", "right"} and runtime.policy.fresh("left", time.monotonic_ns()) and runtime.policy.fresh("right", time.monotonic_ns()):
                break
            time.sleep(0.01)
        else:
            pytest.fail("Workers did not become ready")
        assert runtime.results["left"].get().target.counts[1] == 2000
        assert runtime.results["right"].get().target.counts[1] == 4000
        now = time.monotonic_ns()
        runtime.keys.put(ControlEvent("A", "test", 1, now))
        runtime.keys.put(ControlEvent("E", "test", 2, now))
        runtime.keys.put(ControlEvent("E", "test", 2, now))
        start = time.monotonic()
        runtime.tick()
        assert time.monotonic()-start < 0.1
        assert runtime.policy.mode == "follow" and runtime.policy.enabled
        logs = capsys.readouterr().out
        assert "action=A result=applied" in logs
        assert "action=E result=ignored: duplicate/out-of-order" in logs
        runtime.processes["body"].terminate()
        runtime.processes["body"].join(2)
        runtime.tick()
        assert "body" in runtime.policy.failures
        assert "left" not in runtime.policy.failures
        assert len({p.pid for p in runtime.processes.values()}) == 4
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
        assert runtime.output.get() is None
    finally:
        runtime.close()
    assert all(not p.is_alive() for p in runtime.processes.values())
    assert all(not t.is_alive() for t in runtime.threads)
    assert runtime.output.get() is None
    assert "action=STOP result=publication-revoked" in capsys.readouterr().out


def test_startup_failure_is_reported_and_all_workers_reaped():
    runtime = LiveRuntime(settings(), source_entry=idle_source, body_entry=failed_body, keyboard=False)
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


def test_transition_and_reconnection_do_not_reuse_early_a():
    from rp_teleop.runtime.selection import TargetSelector
    config, now = settings(), 1_000_000_000
    selector = TargetSelector(HandTarget((0,)*6), 300_000_000)
    end = HandTarget((10000,)*6)
    assert selector.select(end, "follow", now).counts == (0,)*6
    assert selector.select(end, "follow", now+150_000_000).counts == (5000,)*6
    assert selector.select(None, None, now+200_000_000).counts == (5000,)*6
    assert selector.select(end, "follow", now+300_000_000).counts == (5000,)*6
    assert selector.select(end, "follow", now+600_000_000).counts == (10000,)*6
    p = policy(config)
    frames, candidates = samples(config, now)
    p.observe(frames, candidates, {}, now)
    event(p, "A", now, 1)
    event(p, "E", now, 2)
    frames, candidates = samples(config, now+100, 2, 2)
    p.observe(frames, candidates, {}, now+100)
    p.event(ControlEvent("A", "test", 3, now+50), now+100)
    assert not any(p.decide(now+100).allowed)


def test_real_gmr_resources_and_finite_solve():
    pytest.importorskip("mujoco")
    pytest.importorskip("mink")
    import importlib.util
    if importlib.util.find_spec("general_motion_retargeting") is None:
        pytest.skip("Optional GMR extra is not installed")
    from rp_teleop.processors.body import BodyProcessor
    config = settings()
    processor = BodyProcessor(config.gmr, config.preview.stand.joint_names)
    frames, _ = samples(config, time.monotonic_ns())
    target = processor.process(frames["body"])
    assert processor.scaled is not None and "Pelvis" in processor.scaled.names
    assert len(body_values(target)) == 35
    assert target.joint_names == config.preview.stand.joint_names
    assert sum(v*v for v in target.root_wxyz) == pytest.approx(1)
    target2 = processor.process(replace(frames["body"], generation=2))
    assert len(target2.positions) == 28


def test_getter_buttons_work_without_callbacks_and_do_not_double_toggle(capsys):
    from types import SimpleNamespace
    from rp_teleop.runtime.buffers import Latest, StopSignal
    config = replace(settings(), buttons={"right_primary": "A", "left_primary": "X", "right_secondary": "E"})
    sdk = SimpleNamespace(a=0.0, x=False, b=False)
    sdk.get_A_button = lambda: sdk.a
    sdk.get_X_button = lambda: sdk.x
    sdk.get_B_button = lambda: sdk.b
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
    assert events.get_nowait().action == "E"
    # A stale callback must not synthesize release followed by a second press.
    adapter.handle(sdk_snapshot())
    adapter.poll_buttons(sdk)
    assert events.empty()
    assert "action=A" in capsys.readouterr().out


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
    for key in ("robot", "hands", "gmr", "controller"):
        doc[key] = str((CONFIG.parent / doc[key]).resolve())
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
                      dict.fromkeys(CHANNELS, 5_000_000_000), dict.fromkeys(CHANNELS, 1_000_000_000),
                      output_enabled=True)
    start = 1_000_000_000
    sequence = 0

    def feed(now, x=10, y=20, angle=1.0, generation=1):
        nonlocal sequence
        sequence += 1
        frames, candidates = samples(config, now, sequence, generation)
        positions = list(config.preview.stand.positions)
        positions[config.preview.stand.joint_names.index("left_elbow_joint")] += .2
        target = replace(config.preview.stand, positions=positions,
                         root_position=(x, y, 1.0), root_wxyz=yaw_quat(angle))
        candidates["body"] = replace(candidates["body"], target=target)
        p.observe(frames, candidates, {}, now)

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
    anchor = p._body_anchor
    event(p, "A", start+1_000_000_002, 3)
    assert p._body_anchor == anchor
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
    assert p._body_anchor.body(p.candidates["body"].target).root_position != held.root_position
    event(p, "E", lost_time+100_000_002, 6)
    event(p, "E", lost_time+100_000_003, 7)
    assert not any(p.decide(lost_time+100_000_003).allowed)
    event(p, "A", lost_time+100_000_004, 8)
    resumed = p.decide(lost_time+100_000_004)
    assert resumed.snapshot.body == held
    assert all(resumed.allowed)
    assert yaw(p._body_anchor.body(p.candidates["body"].target).root_wxyz) == pytest.approx(yaw(held.root_wxyz))
    from rp_teleop.runtime.selection import BodyAnchor
    tilted = replace(config.preview.stand, root_wxyz=(math.cos(.1), math.sin(.1), 0, 0))
    mapped = BodyAnchor.between(tilted, stood).body(tilted)
    w, x, y, z = mapped.root_wxyz
    assert math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y)) == pytest.approx(.2)
    assert yaw(mapped.root_wxyz) == pytest.approx(yaw(stood.root_wxyz))


def test_human_ground_and_heading_follow_reference_without_gating_input():
    import math
    from rp_teleop.contracts.frames import BODY_NAMES
    from rp_teleop.runtime.selection import yaw_quat
    config, now = settings(), 1_000_000_000
    p = RuntimePolicy(config.preview.stand,
                      {s: controller_target((0, 0), config.controller[s]) for s in ("left", "right")},
                      config.timeout_ns, dict.fromkeys(CHANNELS, 0),
                      human_height_config={"height_bootstrap_frames": 2})

    def feed(sequence, angle=0, dz=0, generation=1, solve=True, target_angle=None):
        stamp = now + sequence*10_000_000
        frames, candidates = samples(config, stamp, sequence, generation)
        # A forward segment and feet expose heading and floor changes independently.
        values = []
        for index in range(24):
            offset = 1 if index == 3 else 0
            z = .2 if index in (10, 11) else 1.2
            values.extend((4+offset*math.cos(angle), 3+offset*math.sin(angle), z+dz, *yaw_quat(angle)))
        frames["body"] = replace(frames["body"], values=values)
        target_angle = angle if target_angle is None else target_angle
        candidates["body"] = replace(candidates["body"], frame=frames["body"],
                                     target=replace(config.preview.stand, root_wxyz=yaw_quat(target_angle),
                                                    root_position=(4, 3, 1+dz)))
        p.observe(frames, candidates if solve else {}, {}, stamp)
        return stamp, p.decide(stamp).snapshot

    _, startup = feed(1, angle=.8, target_angle=0)
    assert startup.body.root_wxyz == pytest.approx(yaw_quat(0))
    assert p._human_anchor is p._body_anchor
    _, calibrated = feed(2)
    assert min(v[2] for v in calibrated.preview.human.positions) == pytest.approx(0)
    stamp, airborne = feed(3, angle=.8, dz=.4)
    assert min(v[2] for v in airborne.preview.human.positions) == pytest.approx(.4)
    assert airborne.body == config.preview.stand
    # Polling the same frame does not advance floor calibration or remove jump Z.
    assert p.decide(stamp+1).snapshot.preview.human == airborne.preview.human
    event(p, "A", stamp+1, 1)
    selected = p.decide(stamp+1).snapshot
    human = dict(zip(BODY_NAMES, selected.preview.human.positions))
    forward = tuple(a-b for a, b in zip(human[BODY_NAMES[3]], human["Pelvis"]))
    assert forward[:2] == pytest.approx((1, 0))
    assert selected.body.root_position[2] == pytest.approx(1.4)
    assert not p.enabled  # A + E off still updates the sole robot target.
    held = selected.body
    # Fresh input with no current-generation solve still displays its skeleton.
    _, recovered = feed(4, angle=1.2, generation=2, solve=False)
    assert recovered.preview.human is not None and recovered.body == held
    stamp, recovered = feed(5, angle=1.4, generation=2)
    assert recovered.body == held
    event(p, "A", stamp+1, 2)
    resumed = p.decide(stamp+1).snapshot
    human = dict(zip(BODY_NAMES, resumed.preview.human.positions))
    assert human[BODY_NAMES[3]][1]-human["Pelvis"][1] == pytest.approx(0)
