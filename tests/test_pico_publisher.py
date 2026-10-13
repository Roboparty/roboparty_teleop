import threading
import time
from dataclasses import replace

import pytest

from unified_teleop.config import TeleopConfig
from unified_teleop.processors import RobotReference
from unified_teleop.runner import UnifiedTeleopRunner
from unified_teleop.runtime.pico_publisher import AcquisitionPicoPublisher
from unified_teleop.sources import SourceFrame


def config():
    return TeleopConfig(
        components=("hands", "controllers"), processors=(), outputs=(), retarget=False,
        pico_topics={"enabled": True, "required": True, "independent": True},
    )


def frame(stamp, trigger=0.0):
    return SourceFrame(timestamp_ns=stamp, hands={"left": {"is_active": False}},
                       controllers={"right": {"trigger": trigger}})


class Observer:
    def __init__(self):
        self.frames = []
        self.received = threading.Event()
        self.closed = False

    def start(self):
        pass

    def on_component_frame(self, value, changes):
        self.frames.append((value, changes))
        self.received.set()

    def raise_if_failed(self):
        pass

    def close(self):
        self.closed = True


def test_body_wait_does_not_block_acquisition_publication():
    observer = Observer()
    runner = UnifiedTeleopRunner(config())
    publisher = runner._acquisition_publisher
    publisher._observer = observer
    entered, release = threading.Event(), threading.Event()

    class SlowBody:
        name = "slow_body"
        required_components = frozenset({"controllers"})

        def process(self, _frame):
            entered.set()
            assert release.wait(2)
            return RobotReference(1, 1, self.name)

    runner.pipeline.processors = [SlowBody()]
    producer = threading.Thread(target=runner.pipeline.handle_source_frame, args=(frame(1),))
    publisher.start()
    producer.start()
    try:
        assert entered.wait(1)
        runner._buffer_recording_frame(frame(2, 0.2))
        assert observer.received.wait(1)
        assert producer.is_alive()
        assert len(observer.frames) == 1
        assert observer.frames[0][0].controllers["right"].trigger == 0.2
    finally:
        release.set()
        producer.join(2)
        publisher.close()
    assert observer.closed


def test_slow_publish_does_not_block_submission_and_keeps_only_latest():
    release, entered = threading.Event(), threading.Event()

    class SlowObserver(Observer):
        def on_component_frame(self, value, changes):
            if not self.frames:
                entered.set()
                assert release.wait(2)
            super().on_component_frame(value, changes)

    observer = SlowObserver()
    worker = AcquisitionPicoPublisher(config(), observer=observer)
    worker.start()
    try:
        worker.submit_source(frame(1))
        assert entered.wait(1)
        submitted = threading.Event()

        def produce():
            for index in range(2, 101):
                worker.submit_source(frame(index, index / 100))
            submitted.set()

        producer = threading.Thread(target=produce)
        producer.start()
        assert submitted.wait(0.5)
        release.set()
        producer.join(1)
        deadline = time.monotonic() + 1
        while len(observer.frames) < 2 and time.monotonic() < deadline:
            time.sleep(0.002)
        assert [value.timestamp_ns for value, _ in observer.frames] == [1, 100]
    finally:
        release.set()
        worker.close()


def test_device_clock_does_not_refresh_frozen_components():
    observer = Observer()
    worker = AcquisitionPicoPublisher(config(), observer=observer)
    worker.start()
    try:
        worker.submit_source(frame(1))
        assert observer.received.wait(1)
        observer.received.clear()
        worker.submit_source(frame(2))
        assert not observer.received.wait(0.1)
        worker.submit_source(frame(3, 0.5))
        assert observer.received.wait(1)
        assert "controller:right:joy" in observer.frames[-1][1]
        assert "hands" not in observer.frames[-1][1]
    finally:
        worker.close()


def test_independent_is_opt_in_and_polling_uses_input_thread(monkeypatch):
    base = replace(config(), pico_topics={"enabled": True})
    assert not base.pico_topics["independent"]
    runner = UnifiedTeleopRunner(config())
    calls = []
    monkeypatch.setattr(runner, "_run_callback", lambda **kwargs: calls.append(kwargs))
    runner._run_polling()
    assert calls == [{"native": False}]
    with pytest.raises(ValueError, match="requires enabled"):
        replace(base, pico_topics={"independent": True})


def test_required_publisher_failure_propagates_without_visualization():
    entered = threading.Event()

    class BrokenObserver(Observer):
        def on_component_frame(self, value, changes):
            entered.set()
            raise ValueError("publish failed")

    worker = AcquisitionPicoPublisher(config(), observer=BrokenObserver())
    worker.start()
    worker.submit_source(frame(1))
    assert entered.wait(1)
    worker.close()
    worker.submit_source(frame(2))
    with pytest.raises(RuntimeError, match="publisher failed"):
        worker.on_component_frame(None, frozenset())
    with pytest.raises(RuntimeError, match="publisher failed"):
        worker.on_selected_frame(None)
