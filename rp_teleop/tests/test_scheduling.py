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


def test_spawn_source_prepares_and_solver_runs_without_runtime_ticks():
    config = replace(settings(), ros_enabled=False, performance_log=False)
    runtime = LiveRuntime(config, source_entry=emitting_source, body_entry=slow_body, keyboard=False)
    runtime.start()
    try:
        deadline = time.monotonic()+8
        while runtime.results["body"].get() is None and time.monotonic() < deadline:
            time.sleep(.01)
        result = runtime.results["body"].get()
        assert result is not None
        assert result.frame.sequence > 1
        assert runtime.body_input.get().frame.sequence >= result.frame.sequence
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
    worker = threading.Thread(target=body_worker, args=(config, runtime.body_input,
                              runtime.results["body"], runtime.stop, runtime.status["body"]))
    worker.start()
    try:
        frames, _ = samples(config, time.monotonic_ns())
        runtime.inputs["body"].put(frames["body"])
        assert solved.wait(2)
        prepared = runtime.body_input.get()
        runtime.body_input.put(prepared)
        expired = replace(prepared.frame, sequence=2,
                          received_ns=time.monotonic_ns()-config.timeout_ns["body"]-1)
        runtime.body_input.put(replace(prepared, frame=expired))
        time.sleep(.1)
        assert calls == [1]
        invalid = replace(frames["body"], sequence=3, valid=False, values=())
        runtime.inputs["body"].put(invalid)
        assert runtime.body_input.get() is None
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
    from rp_teleop.processors.human import PicoHumanPreprocessor
    template = PicoHumanPreprocessor(config.body).process(frames['body'])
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
        return replace(template, frame=replace(template.frame, sequence=now[0] // 5_000_000,
                                                received_ns=now[0]))

    monkeypatch.setattr(body, 'create_body_processor', Solver)
    monkeypatch.setattr(workers, 'time', SimpleNamespace(monotonic_ns=lambda: now[0]))
    body_worker(config, SimpleNamespace(get=latest), SimpleNamespace(put=results.append),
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


@pytest.mark.parametrize("publish_ms, expected_ms", [(3, [0, 20, 40]), (10, [0, 40, 80])])
def test_ros_deadlines_compensate_work_and_skip_overruns(monkeypatch, publish_ms, expected_ms):
    config = settings()
    frames, candidates = samples(config, 0)
    snapshot = SimpleNamespace(body=candidates["body"].target,
                               left_hand=candidates["left"].target,
                               right_hand=candidates["right"].target)
    decision = SimpleNamespace(allowed=(True, True, True), deadlines_ns=(10**12,)*3,
                               lease_ns=10**12, snapshot=snapshot, input_stamps=((1, 0),)*3)
    now = [0]
    starts, waits = [], []

    class Publisher:
        def __init__(self, topic):
            self.topic = topic

        def publish(self, message):
            if self.topic == config.ros_topics["body"]:
                starts.append(now[0]/1e6)
            now[0] += publish_ms*1_000_000

    class Stop:
        def is_set(self):
            return len(waits) >= 3

        def wait(self, seconds):
            waits.append(seconds)
            now[0] += round(seconds*1e9)

    node = SimpleNamespace(create_publisher=lambda kind, topic, qos: Publisher(topic),
                           destroy_node=lambda: None)
    context = SimpleNamespace(ok=lambda: True, shutdown=lambda: None)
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
    monkeypatch.setattr(ros2, "time", SimpleNamespace(monotonic_ns=lambda: now[0]))
    output = ros2.RosOutput(config, SimpleNamespace(get=lambda: decision), Stop())
    output._run()
    assert output.error is None
    assert starts == expected_ms
    assert output.sent == dict.fromkeys(("body", "left", "right"), 3)
    assert output.measurements["body"] == (3, expected_ms[-1]*1_000_000, (1, 0))
