from __future__ import annotations

from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from types import MappingProxyType

import pytest

from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.runner import UnifiedTeleopRunner, build_sinks
from roboparty_teleop.runtime.interrupt import run_with_timeout
from roboparty_teleop.sources import PollingCallbackAdapter
from roboparty_teleop.sources.base import SourceFrame


class LifecycleSink:
    def __init__(self, *, fail_open=False, fail_close=False):
        self.fail_open = fail_open
        self.fail_close = fail_close
        self.opened = False
        self.close_calls = 0

    def open(self):
        if self.fail_open:
            raise RuntimeError("open failed")
        self.opened = True

    def close(self):
        self.close_calls += 1
        self.opened = False
        if self.fail_close:
            raise RuntimeError("close failed")


def test_runner_raw_button_preserves_unknown_mapping_value():
    frame = SourceFrame(
        timestamp_ns=1,
        controllers={
            "right": MappingProxyType({"primary_button": None}),
        },
    )

    assert UnifiedTeleopRunner._raw_button(frame, "right", "primary") is None


def empty_config(**overrides):
    values = dict(
        processors=(),
        outputs=(),
        components=("body",),
        rate_hz=1000.0,
        freshness_timeout_ms=5.0,
        startup_timeout_ms=5.0,
    )
    values.update(overrides)
    return TeleopConfig(**values)


def output_config(**overrides):
    return empty_config(
        components=("body", "controllers"),
        processors=("rp1_body",),
        processor_options={"rp1_body": {"retargeter": "none"}},
        outputs=(
            {"type": "zmq", "processor": "rp1_body", "endpoint": "tcp://127.0.0.1:1"},
        ),
        supervision={"delayed_after_ms": 1.0, "stale_after_ms": 5.0},
        **overrides,
    )


def test_open_failure_rolls_back_already_open_sinks():
    runner = UnifiedTeleopRunner(output_config())
    first, second = LifecycleSink(), LifecycleSink(fail_open=True)
    runner._supervisor_worker.routes = {"rp1_body": [first, second]}
    with pytest.raises(RuntimeError, match="output worker failed") as error:
        runner._open()
    assert "open failed" in str(error.value.__cause__)
    assert first.close_calls == 1
    assert not first.opened


def test_close_attempts_every_sink_after_source_and_sink_failures():
    class FailingSource:
        def close(self):
            raise RuntimeError("source close failed")

    runner = UnifiedTeleopRunner(output_config())
    first, second = LifecycleSink(), LifecycleSink(fail_close=True)
    for sink in (first, second):
        sink.publish = lambda _payload: None
    runner._supervisor_worker.routes = {"rp1_body": [first, second]}
    runner._supervisor_worker.deploy_policy = None
    runner._source = FailingSource()
    runner._supervisor_worker.start()
    runner._close()
    assert first.close_calls == second.close_calls == 1
    assert len(runner._close_errors) == 2


def test_runner_stops_output_before_waiting_for_keyboard(monkeypatch, capsys):
    from types import SimpleNamespace

    events = []
    runner = UnifiedTeleopRunner(empty_config())
    def stop():
        events.append('stop')
        raise TimeoutError('reference supervisor worker did not stop')
    runner._supervisor_worker = SimpleNamespace(stop=stop)
    runner._keyboard = SimpleNamespace(close=lambda: events.append('keyboard'))
    monkeypatch.setattr('roboparty_teleop.runner.restore_default_signals', lambda: None)
    runner._close()
    assert events == ['stop', 'keyboard']
    assert len(runner._close_errors) == 1
    assert 'worker did not stop' in capsys.readouterr().err


@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_cli_signal_runs_cleanup_and_restores_force_exit(signal_name):
    if not hasattr(signal, signal_name):
        pytest.skip(f"{signal_name} is unavailable")
    result = subprocess.run(
        [sys.executable, "-c", """
import signal
import sys
from roboparty_teleop import __main__ as cli
from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.runner import UnifiedTeleopRunner

signum = getattr(signal, sys.argv[1])
sys.argv = ["roboparty_teleop", "--run"]
cli.load_config = lambda *_, **__: TeleopConfig(processors=(), outputs=(), components=("body",))
original_close = UnifiedTeleopRunner._close

def receive_signal(self):
    signal.raise_signal(signum)
    raise AssertionError("termination signal ignored")

def close(self):
    original_close(self)
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            assert signal.getsignal(getattr(signal, name)) == signal.SIG_DFL
    print("shutdown complete", flush=True)

UnifiedTeleopRunner._run_input_loop = receive_signal
UnifiedTeleopRunner._close = close
cli.main()
""", signal_name],
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "shutdown complete" in result.stdout, result.stderr
    assert "KeyboardInterrupt" in result.stderr


def test_output_route_must_name_a_configured_processor():
    from dataclasses import replace

    config = replace(
        output_config(),
        outputs=(
            {"type": "zmq", "processor": "typo", "endpoint": "tcp://127.0.0.1:1"},
        ),
    )
    with pytest.raises(ValueError, match="unconfigured processor"):
        build_sinks(config)


class BlockingSource:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.close_calls = 0

    def start(self):
        pass

    def poll(self):
        self.entered.set()
        self.release.wait()
        return None

    def close(self):
        self.close_calls += 1


def test_run_with_timeout_gives_up_on_blocking_call():
    started = time.monotonic()
    assert run_with_timeout(threading.Event().wait, timeout_s=0.2, name="block") is False
    assert time.monotonic() - started < 1.0


def test_close_returns_when_source_close_blocks():
    class BlockingSource:
        def close(self):
            threading.Event().wait()

    runner = UnifiedTeleopRunner(empty_config())
    runner._source = BlockingSource()
    started = time.monotonic()
    runner._close(source_close_timeout_s=0.2)
    assert time.monotonic() - started < 1.0
    assert any(isinstance(exc, TimeoutError) for exc in runner._close_errors)


def test_stuck_poll_thread_does_not_close_sdk_concurrently():
    source = BlockingSource()
    adapter = PollingCallbackAdapter(source, lambda _frame: None, period_s=0.001)
    adapter.start()
    assert source.entered.wait(1.0)
    with pytest.raises(TimeoutError, match="SDK left open"):
        adapter.stop(join_timeout_s=0.001)
    assert source.close_calls == 0
    source.release.set()
    adapter.stop(join_timeout_s=1.0)
    assert source.close_calls == 1


def test_poll_thread_failure_is_reported_to_owner():
    class FailingSource:
        def start(self):
            pass

        def poll(self):
            raise ValueError("poll failed")

        def close(self):
            pass

    adapter = PollingCallbackAdapter(
        FailingSource(), lambda _frame: None, period_s=0.001
    )
    adapter.start()
    deadline = time.monotonic() + 1.0
    while adapter._error is None and time.monotonic() < deadline:
        time.sleep(0.001)
    with pytest.raises(RuntimeError, match="polling thread failed") as exc_info:
        adapter.raise_if_failed()
    assert isinstance(exc_info.value.__cause__, ValueError)
    adapter.stop()


def test_callback_mode_times_out_before_first_frame_and_closes_source():
    class SilentCallbackSdk:
        def __init__(self):
            self.callback = None
            self.closed = False

        def init(self):
            pass

        def register_frame_callback(self, callback):
            self.callback = callback

        def clear_frame_callback(self):
            self.callback = None

        def close(self):
            self.closed = True

    sdk = SilentCallbackSdk()
    runner = UnifiedTeleopRunner(empty_config(source_mode="callback"), sdk=sdk)
    with pytest.raises(RuntimeError, match="first frame"):
        runner.run()
    assert sdk.callback is None
    assert sdk.closed


def test_polling_mode_times_out_before_first_frame_and_closes_sdk():
    class SilentSdk:
        def __init__(self):
            self.closed = False

        def init(self):
            pass

        def close(self):
            self.closed = True

        def is_body_data_available(self):
            return False

    sdk = SilentSdk()
    runner = UnifiedTeleopRunner(empty_config(), sdk=sdk)
    with pytest.raises(RuntimeError, match="first frame"):
        runner.run()
    assert sdk.closed


def test_failing_source_is_reported_without_waiting_for_the_startup_timeout(monkeypatch):
    class BrokenSource:
        def __init__(self, *_args, **_kwargs):
            pass

        def start(self):
            pass

        def poll(self):
            raise ValueError("SDK failed")

        def close(self):
            pass

    monkeypatch.setattr("roboparty_teleop.runner.XRobotPollingSource", BrokenSource)
    runner = UnifiedTeleopRunner(empty_config(startup_timeout_ms=30_000.0))
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="polling thread failed"):
        runner.run()
    assert time.monotonic() - started < 2.0
