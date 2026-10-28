"""Input-driven solving and fixed-cadence publication without hardware."""

from dataclasses import replace
import multiprocessing as mp
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from rp_teleop.outputs import ros2
from rp_teleop.contracts.frames import TargetCandidate
from rp_teleop.processors import body
from rp_teleop.runtime.buffers import SharedLatest
from rp_teleop.runtime.live import LiveRuntime
from rp_teleop.runtime.workers import body_worker
from rp_teleop.runtime import workers
from rp_teleop.runtime import live, session
from rp_teleop.contracts.frames import CHANNELS, ControlEvent
from rp_teleop.live_config import LiveConfig
from rp_teleop.sources import pnlink
from test_runtime import settings, samples, idle_source, slow_body


def test_notifications_coalesce_and_rearm():
    box = SharedLatest(mp.get_context("spawn"), notify=True)
    assert not box.wait(0)
    for value in range(1000):
        assert box.put(value)
    assert box.wait(0)
    assert box.get() == 999
    assert not box.wait(0)
    box.put(1000)
    assert box.wait(0)
    assert box.get() == 1000


def emitting_source(config, inputs, events, stop, status, commands):
    status.put(("ready", "test source"))
    sequence = 0
    while not stop.is_set():
        sequence += 1
        frames, _ = samples(config, time.monotonic_ns(), sequence)
        inputs["body"].put(frames["body"])
        stop.wait(.01)


def test_spawn_worker_prepares_and_solves_without_runtime_ticks():
    config = replace(settings(), ros_enabled=False, performance_log=False)
    runtime = LiveRuntime(config, source_entry=emitting_source, body_entry=slow_body, keyboard=False)
    runtime.start()
    try:
        deadline = time.monotonic()+8
        result = None
        while time.monotonic() < deadline:
            result = runtime.results["body"].get()
            if result is not None and result.frame.sequence > 1:
                break
            time.sleep(.01)
        assert result is not None
        assert result.frame.sequence > 1
        assert runtime.prepared["body"].get().frame.sequence >= result.frame.sequence
        assert runtime.output.get() is None  # No policy tick or publication permission.
    finally:
        runtime.close()


def test_body_worker_wakes_on_input_and_skips_duplicate_or_expired_frames(monkeypatch):
    config = replace(settings(), ros_enabled=False, performance_log=False)
    runtime = LiveRuntime(config, source_entry=idle_source, keyboard=False)
    solved = threading.Event()
    calls = []

    class Solver:
        minimum_period_ns = 0

        def __init__(self, *args):
            pass

        def process(self, prepared):
            calls.append(prepared.frame.sequence)
            solved.set()
            return TargetCandidate(prepared.frame, time.monotonic_ns(), config.preview.stand)

    monkeypatch.setattr(body, "create_body_processor", Solver)
    worker = threading.Thread(target=body_worker, args=(config, runtime.inputs["body"], runtime.prepared["body"],
                              runtime.results["body"], runtime.stop, runtime.status["body"]))
    worker.start()
    try:
        frames, _ = samples(config, time.monotonic_ns())
        runtime.inputs["body"].put(frames["body"])
        assert solved.wait(2)
        prepared = runtime.prepared["body"].get()
        runtime.inputs["body"].put(prepared.frame)
        expired = replace(prepared.frame, sequence=2,
                          received_ns=time.monotonic_ns()-config.timeout_ns["body"]-1)
        runtime.inputs["body"].put(expired)
        time.sleep(.1)
        assert calls == [1]
        invalid = replace(frames["body"], sequence=3, valid=False, values=())
        runtime.inputs["body"].put(invalid)
        deadline = time.monotonic()+1
        while runtime.prepared["body"].get() is not None and time.monotonic() < deadline:
            time.sleep(.001)
        assert runtime.prepared["body"].get() is None
        assert not runtime.inputs["body"].get().valid
    finally:
        runtime.stop.set()
        worker.join(2)
        runtime.close()
    assert not worker.is_alive()


@pytest.mark.parametrize('solve_ms, expected', [(3, [0, 4, 8]), (25, [0, 5, 10])])
def test_pn_worker_rate_limit_takes_latest_after_wait(monkeypatch, solve_ms, expected):
    config = replace(settings(), performance_log=False)
    frames, _ = samples(config, 0)
    template = frames['body']
    now, calls, results = [0], [], []

    class Stop:
        def is_set(self):
            return len(results) == 3

        def wait(self, seconds):
            now[0] += round(seconds * 1e9)
            return False

    class Solver:
        minimum_period_ns = 20_000_000

        def __init__(self, *args):
            pass

        def process(self, prepared):
            calls.append(prepared.frame.sequence)
            now[0] += solve_ms * 1_000_000
            return TargetCandidate(prepared.frame, now[0], config.preview.stand)

    def latest():
        return replace(template, sequence=now[0] // 5_000_000, received_ns=now[0])

    monkeypatch.setattr(body, 'create_body_processor', Solver)
    monkeypatch.setattr(workers, 'time', SimpleNamespace(monotonic_ns=lambda: now[0]))
    body_worker(config, SimpleNamespace(get=latest), SimpleNamespace(put=lambda value: None),
                SimpleNamespace(put=results.append),
                Stop(), SimpleNamespace(put=lambda value: None))
    assert calls == expected
    assert len(results) == 3


@pytest.mark.parametrize("work_ms, expected_ms", [(6, [0, 20, 40]), (25, [0, 40, 80])])
def test_pn_acquisition_period_includes_work_and_skips_overruns(monkeypatch, work_ms, expected_ms):
    now, starts, closed = [0], [], []

    def poll():
        starts.append(now[0] / 1e6)
        now[0] += work_ms * 1_000_000

    class Stop:
        def is_set(self):
            return len(starts) == 3

        def wait(self, seconds):
            now[0] += round(seconds * 1e9)

    monkeypatch.setattr(pnlink, "time", SimpleNamespace(monotonic_ns=lambda: now[0]))
    monkeypatch.setattr(pnlink, "_provider", lambda _: SimpleNamespace(poll=poll, close=lambda: closed.append(True)))
    pnlink.source_worker(settings(), {}, None, Stop(), SimpleNamespace(put=lambda _: None))
    assert starts == expected_ms
    assert closed == [True]


@pytest.fixture
def ros_transport(monkeypatch):
    clock, messages, destroyed = [1_000_000_000], [], []
    state = SimpleNamespace(cost_ns=0, on_publish=lambda: None)
    class Publisher:
        def __init__(self, topic):
            self.topic = topic

        def publish(self, message):
            state.on_publish()
            messages.append((self.topic, clock[0], list(message.data)))
            clock[0] += state.cost_ns

    node = SimpleNamespace(create_publisher=lambda kind, topic, qos: Publisher(topic),
                           destroy_node=lambda: destroyed.append("node"))
    context = SimpleNamespace(ok=lambda: True, shutdown=lambda: destroyed.append("context"))
    policy = SimpleNamespace(RELIABLE=1, KEEP_LAST=1, VOLATILE=1)
    modules = {
        "rclpy": SimpleNamespace(init=lambda **kw: None, create_node=lambda *a, **kw: node),
        "rclpy.context": SimpleNamespace(Context=lambda: context),
        "rclpy.qos": SimpleNamespace(QoSProfile=lambda **kw: kw, ReliabilityPolicy=policy,
                                     HistoryPolicy=policy, DurabilityPolicy=policy),
        "std_msgs.msg": SimpleNamespace(Float32MultiArray=SimpleNamespace, Int32MultiArray=SimpleNamespace),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    fake_time = SimpleNamespace(monotonic_ns=lambda: clock[0])
    monkeypatch.setattr(ros2, "time", fake_time)
    monkeypatch.setattr(live, "time", fake_time)
    monkeypatch.setattr(session, "time", fake_time)
    return SimpleNamespace(clock=clock, messages=messages, state=state, destroyed=destroyed)


def prepared_runtime(monkeypatch):
    config = replace(settings(), initial_e=True, performance_log=False,
                     transition_ns=dict.fromkeys(CHANNELS, 0))
    runtime = LiveRuntime(config, keyboard=False)
    monkeypatch.setattr(runtime, "_health", lambda _: None)
    runtime.ros.start()
    return runtime


def inject(runtime, now, sequence, generation=1):
    frames, candidates = samples(runtime.config, now, sequence, generation)
    body = candidates["body"].target
    positions = (*body.positions[:3], body.positions[3] + sequence * .01, *body.positions[4:])
    candidates["body"] = replace(candidates["body"], target=replace(body, positions=positions))
    for channel in CHANNELS:
        runtime.inputs[channel].put(frames[channel])
        runtime.results[channel].put(candidates[channel])


@pytest.mark.parametrize("publish_ms, preview_ms, expected_ms", [
    (3, 0, [20, 40, 60]), (10, 0, [20, 60, 100]), (3, 35, [20, 80, 140]),
])
def test_one_clock_selects_and_publishes_before_preview_without_catchup(
        monkeypatch, ros_transport, publish_ms, preview_ms, expected_ms):
    runtime = prepared_runtime(monkeypatch)
    transport = ros_transport
    origin = transport.clock[0]
    transport.state.cost_ns = publish_ms * 1_000_000
    cycles = []

    def tick():
        now = transport.clock[0]
        cycles.append(now)
        inject(runtime, now, len(cycles))
        if len(cycles) == 1:
            runtime.keys.put(ControlEvent("A", "test", 1, now))
        snapshot = runtime.tick()
        assert runtime.ros.sent["body"] == len(cycles)
        assert runtime.ros.measurements["body"][2] == (1, now)
        return snapshot

    def preview(_):
        assert runtime.ros.sent["body"] == len(cycles)
        transport.clock[0] += preview_ms * 1_000_000

    def wait(seconds):
        if len(cycles) == 3:
            return True
        transport.clock[0] += round(seconds * 1e9)
        return False

    fake = SimpleNamespace(
        start=lambda: None, close=runtime.close,
        config=SimpleNamespace(host="localhost"), server=SimpleNamespace(get_port=lambda: 8082),
        _stop=SimpleNamespace(wait=wait),
        observer=SimpleNamespace(raise_if_failed=lambda: None, submit=preview),
        live=SimpleNamespace(config=runtime.config, stop=runtime.stop, tick=tick),
    )
    session.TeleopSession.run(fake)
    body_times = [(stamp-origin)/1e6 for topic, stamp, _ in transport.messages
                  if topic == runtime.config.ros_topics["body"]]
    assert body_times == expected_ms
    knees = [values[10] for topic, _, values in transport.messages
             if topic == runtime.config.ros_topics["body"]]
    assert knees == pytest.approx([runtime.config.preview.stand.positions[3] + i * .01 for i in (1, 2, 3)])
    assert runtime.ros.sent == dict.fromkeys(CHANNELS, 3)
    assert transport.destroyed == ["node", "context"]


def test_tick_publishes_before_preview_preparation(monkeypatch, ros_transport):
    runtime = prepared_runtime(monkeypatch)
    original = runtime.policy.preview
    def preview(now):
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 1)
        return original(now)
    monkeypatch.setattr(runtime.policy, "preview", preview)
    try:
        runtime.tick()
    finally:
        runtime.close()


def test_same_cycle_permissions_expiry_and_recovery(monkeypatch, ros_transport):
    runtime = prepared_runtime(monkeypatch)
    clock = ros_transport.clock
    sequence = 0
    def tick(action=None):
        nonlocal sequence
        sequence += 1
        if action:
            runtime.keys.put(ControlEvent(action, "test", sequence, clock[0]))
        runtime.tick()
    try:
        inject(runtime, clock[0], 1)
        tick("A")
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 1)
        tick("E")
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 1)
        tick("E")
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 2)
        clock[0] += max(runtime.config.timeout_ns.values()) + 1
        tick()
        inject(runtime, clock[0], 2, generation=2)
        tick()
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 2)
        tick("A")
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 3)
        tick("X")
        assert runtime.policy.mode == "stand"
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 4)
        tick("STOP")
        assert runtime.stop.is_set()
        assert runtime.ros.sent == dict.fromkeys(CHANNELS, 4)
    finally:
        runtime.close()


@pytest.mark.parametrize("reason", ("stop", "lease", "input"))
def test_revocation_or_expiry_during_serialization_prevents_send(monkeypatch, ros_transport, reason):
    runtime = prepared_runtime(monkeypatch)
    original = ros2.body_values
    def convert(target):
        if reason == "stop":
            runtime.request_stop()
        else:
            decision = runtime.output.get()
            expiry = decision.lease_ns if reason == "lease" else decision.deadlines_ns[0]
            ros_transport.clock[0] = expiry
        return original(target)
    monkeypatch.setattr(ros2, "body_values", convert)
    try:
        inject(runtime, ros_transport.clock[0], 1)
        runtime.keys.put(ControlEvent("A", "test", 1, ros_transport.clock[0]))
        runtime.tick()
        assert not ros_transport.messages
    finally:
        runtime.close()


def test_publish_failure_surfaces_and_cleanup_is_idempotent(monkeypatch, ros_transport):
    runtime = prepared_runtime(monkeypatch)
    def fail():
        raise RuntimeError("DDS failure")
    ros_transport.state.on_publish = fail
    try:
        with pytest.raises(RuntimeError, match="DDS failure"):
            runtime.tick()
        assert runtime.ros.error is not None
        assert not ros_transport.messages
    finally:
        runtime.close()
        runtime.close()
    assert ros_transport.destroyed == ["node", "context"]


def test_channel_expiring_while_body_publishes_does_not_block_other_hand(monkeypatch, ros_transport):
    runtime = prepared_runtime(monkeypatch)
    runtime.policy.timeouts = {**runtime.policy.timeouts, "left": 5_000_000}
    ros_transport.state.cost_ns = 8_000_000
    try:
        inject(runtime, ros_transport.clock[0], 1)
        runtime.keys.put(ControlEvent("A", "test", 1, ros_transport.clock[0]))
        runtime.tick()
        assert runtime.ros.sent == {"body": 1, "left": 0, "right": 1}
    finally:
        runtime.close()


def test_ros_startup_failure_releases_partial_context(monkeypatch, ros_transport):
    def fail(*args, **kwargs):
        raise RuntimeError("node startup failure")
    monkeypatch.setattr(sys.modules["rclpy"], "create_node", fail)
    output = ros2.RosOutput(settings(), threading.Event())
    with pytest.raises(RuntimeError, match="node startup failure"):
        output.start()
    output.close()
    assert not output.ready.is_set()
    assert ros_transport.destroyed == ["context"]


def test_live_config_rejects_two_different_publication_clocks(monkeypatch):
    from rp_teleop import live_config
    original = live_config._document
    def document(path):
        doc = original(path)
        if doc.get("mode") == "live":
            doc = {**doc, "runtime": {**doc["runtime"], "tick_hz": 100}}
        return doc
    monkeypatch.setattr(live_config, "_document", document)
    with pytest.raises(ValueError, match="share one clock"):
        LiveConfig.load("configs/teleop/pnlink.yaml")
