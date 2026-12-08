from __future__ import annotations

import os
from pathlib import Path
import signal
import sys
import time
from typing import Any

import numpy as np
import pytest

from roboparty_teleop.runtime.lanes import (
    ExternalPythonLane,
    InprocLane,
    LaneClosedError,
    LaneRemoteError,
    SpawnLane,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- Top-level spawnable worker factories for SpawnLane tests ---


def make_echo_handler(scale: float = 1.0):
    call_count = 0

    def _handle(arrays: dict[str, np.ndarray], meta: dict[str, Any], reset: bool):
        nonlocal call_count
        call_count += 1
        if meta.get("raise_error"):
            raise ValueError(f"boom:{meta['raise_error']}")
        if meta.get("crash"):
            os._exit(2)
        out = {k: v * scale for k, v in arrays.items()}
        return out, {
            "pid": os.getpid(),
            "calls": call_count,
            "reset": reset,
            "echo": meta.get("tag"),
        }

    return _handle


def make_slow_coalesce_handler(first_delay_s: float = 0.08):
    seen_tags: list[int] = []

    def _handle(arrays: dict[str, np.ndarray], meta: dict[str, Any], reset: bool):
        del reset
        tag = int(meta.get("tag", 0))
        seen_tags.append(tag)
        if len(seen_tags) == 1:
            time.sleep(first_delay_s)
        return arrays, {"seen_count": len(seen_tags), "seen_tags": list(seen_tags)}

    return _handle


def make_failing_factory():
    raise RuntimeError("startup kaboom")


def make_blocking_handler():
    def _handle(arrays: dict[str, np.ndarray], meta: dict[str, Any], reset: bool):
        del arrays, meta, reset
        time.sleep(30.0)
        return {}

    return _handle


# --- InprocLane tests ---


def test_inproc_lane_lifecycle_and_calls():
    closed = {"flag": False}

    class Handler:
        def __call__(self, arrays, meta, reset):
            return {"y": arrays["x"] + 1.0}, {"reset": reset, "tag": meta.get("tag")}

        def close(self):
            closed["flag"] = True

    lane = InprocLane(Handler())
    assert lane.mode == "inproc"
    assert not lane.is_alive
    with pytest.raises(LaneClosedError):
        lane.call({"x": np.array([1.0], dtype=np.float32)})

    with lane:
        assert lane.is_alive
        res = lane.call(
            {"x": np.array([2.0, 3.0], dtype=np.float32)},
            meta={"tag": "a"},
            reset=True,
        )
        assert res.seq == 1
        assert np.allclose(res.arrays["y"], [3.0, 4.0])
        assert res.meta == {"reset": True, "tag": "a"}

        lane.submit(10, time.monotonic_ns(), {"x": np.array([5.0], dtype=np.float32)})
        polled = lane.poll_result()
        assert polled is not None
        assert polled.seq == 10
        assert np.allclose(polled.arrays["y"], [6.0])
        assert lane.poll_result() is None

    assert closed["flag"] is True
    assert not lane.is_alive
    with pytest.raises(LaneClosedError):
        lane.start()


def test_inproc_lane_accepts_plain_array_mapping():
    with InprocLane(lambda arrays, _meta, _reset: {"out": arrays["in"] * 2}) as lane:
        res = lane.call({"in": np.array([4.0], dtype=np.float32)})
        assert np.allclose(res.arrays["out"], [8.0])
        assert res.meta == {}


# --- SpawnLane tests ---


def test_spawn_lane_call_remote_error_and_sigint_ignore():
    lane = SpawnLane(
        "tests.test_lanes:make_echo_handler",
        worker_kwargs={"scale": 2.0},
        startup_timeout_s=15.0,
        call_timeout_s=5.0,
    )
    assert lane.mode == "spawn"
    with lane:
        assert lane.is_alive
        child_pid = lane.ready_meta["pid"]
        assert child_pid != os.getpid()

        res = lane.call(
            {"q": np.array([1.5, -2.0], dtype=np.float32)},
            meta={"tag": "hello"},
            reset=True,
        )
        assert res.seq == 1
        assert np.allclose(res.arrays["q"], [3.0, -4.0])
        assert res.meta["pid"] == child_pid
        assert res.meta["reset"] is True
        assert res.meta["echo"] == "hello"

        # SIGINT should be ignored by the spawned worker
        os.kill(child_pid, signal.SIGINT)
        time.sleep(0.05)
        res2 = lane.call({"q": np.array([5.0], dtype=np.float32)})
        assert np.allclose(res2.arrays["q"], [10.0])

        # Remote handler exception is reported without killing the worker
        with pytest.raises(LaneRemoteError, match="boom:bad_input"):
            lane.call({"q": np.array([1.0], dtype=np.float32)}, meta={"raise_error": "bad_input"})
        assert lane.is_alive
        res3 = lane.call({"q": np.array([7.0], dtype=np.float32)})
        assert np.allclose(res3.arrays["q"], [14.0])

    assert not lane.is_alive


def test_spawn_lane_latest_frame_coalescing():
    lane = SpawnLane(
        "tests.test_lanes:make_slow_coalesce_handler",
        worker_kwargs={"first_delay_s": 0.12},
        startup_timeout_s=15.0,
        call_timeout_s=5.0,
    )
    with lane:
        # Submit frame 1 so the worker enters its 120ms sleep.
        lane.submit(1, time.monotonic_ns(), {"x": np.array([1.0], dtype=np.float32)}, meta={"tag": 1})
        time.sleep(0.02)
        # Burst frames 2..20 while the worker is busy on frame 1.
        for seq in range(2, 21):
            lane.submit(
                seq,
                time.monotonic_ns(),
                {"x": np.array([float(seq)], dtype=np.float32)},
                meta={"tag": seq},
            )

        # Drain until we receive seq 20.
        deadline = time.monotonic() + 5.0
        final = None
        while time.monotonic() < deadline:
            res = lane.poll_result(timeout_s=0.2)
            if res is not None and res.seq == 20:
                final = res
                break
        assert final is not None
        assert float(final.arrays["x"][0]) == 20.0
        # Worker must have coalesced the burst rather than processing all 20 frames.
        assert final.meta["seen_count"] < 10
        assert final.meta["seen_tags"][-1] == 20


def test_spawn_lane_crash_isolation_and_startup_failure():
    lane = SpawnLane(
        "tests.test_lanes:make_echo_handler",
        startup_timeout_s=15.0,
        call_timeout_s=2.0,
    )
    with lane:
        with pytest.raises(LaneClosedError):
            lane.call({"q": np.array([1.0], dtype=np.float32)}, meta={"crash": True})
        assert not lane.is_alive

    bad_lane = SpawnLane(
        "tests.test_lanes:make_failing_factory",
        startup_timeout_s=15.0,
        call_timeout_s=2.0,
    )
    with pytest.raises(LaneRemoteError, match="startup kaboom"):
        bad_lane.start()
    assert not bad_lane.is_alive


def test_spawn_lane_close_does_not_deadlock_on_full_pipe_and_restart_works():
    lane = SpawnLane(
        "tests.test_lanes:make_blocking_handler",
        startup_timeout_s=15.0,
        call_timeout_s=0.2,
    )
    lane.start()
    try:
        # Put worker into 30s sleep and fill the p2c pipe buffer.
        big = {"buf": np.zeros(8192, dtype=np.float32)}
        lane.submit(1, time.monotonic_ns(), big)
        time.sleep(0.05)
        for seq in range(2, 64):
            try:
                lane._endpoint.send(  # type: ignore[union-attr]
                    2,
                    seq=seq,
                    timestamp_ns=time.monotonic_ns(),
                    arrays=big,
                    timeout_s=0.01,
                )
            except TimeoutError:
                break
        t0 = time.monotonic()
        lane.close()
        elapsed = time.monotonic() - t0
        assert elapsed < 4.5
        assert not lane.is_alive
    finally:
        lane.close()

    # Restart after crash cleans up prior resources and serves new requests.
    echo_lane = SpawnLane(
        "tests.test_lanes:make_echo_handler",
        startup_timeout_s=15.0,
        call_timeout_s=5.0,
    )
    try:
        echo_lane.start()
        with pytest.raises(LaneClosedError):
            echo_lane.call({"q": np.array([1.0], dtype=np.float32)}, meta={"crash": True})
        assert not echo_lane.is_alive
        echo_lane.start()
        assert echo_lane.is_alive
        res = echo_lane.call({"q": np.array([3.0], dtype=np.float32)})
        assert np.allclose(res.arrays["q"], [3.0])
    finally:
        echo_lane.close()


# --- ExternalPythonLane tests ---


def _write_external_worker(tmp_path: Path) -> Path:
    script = tmp_path / "external_echo_worker.py"
    script.write_text(
        f"""
import os
import sys

sys.path.insert(0, {str(REPO_ROOT)!r})

import numpy as np
from roboparty_teleop.runtime.lanes import run_binary_worker_loop


def handle(arrays, meta, reset):
    if meta.get("log_stderr"):
        sys.stderr.write(f"worker-stderr:{{meta['log_stderr']}}\\n")
        sys.stderr.flush()
    if meta.get("crash"):
        sys.stderr.write("fatal-crash-marker\\n")
        sys.stderr.flush()
        os._exit(3)
    if meta.get("raise_error"):
        raise RuntimeError(meta["raise_error"])
    out = {{k: v * 3.0 for k, v in arrays.items()}}
    return out, {{
        "pid": os.getpid(),
        "reset": reset,
        "has_pythonpath": "PYTHONPATH" in os.environ,
        "has_pythonhome": "PYTHONHOME" in os.environ,
        "has_teleop_site": "TELEOP_PYTHON_SITE" in os.environ,
        "custom_env": os.environ.get("CUSTOM_TEST_FLAG"),
        "argv": sys.argv[1:],
    }}


if __name__ == "__main__":
    run_binary_worker_loop(
        handle,
        sys.stdin.fileno(),
        sys.stdout.fileno(),
        ready_meta={{"pid": os.getpid(), "script": "external_echo_worker"}},
    )
""".lstrip(),
        encoding="utf-8",
    )
    return script


def test_external_python_lane_clean_env_binary_stdio_and_stderr_drainer(tmp_path: Path):
    worker_script = _write_external_worker(tmp_path)
    polluted_env = dict(os.environ)
    polluted_env["PYTHONPATH"] = "/nonexistent/poison_pythonpath"
    polluted_env["PYTHONHOME"] = "/nonexistent/poison_pythonhome"
    polluted_env["TELEOP_PYTHON_SITE"] = "/nonexistent/poison_site"
    polluted_env["CUSTOM_TEST_FLAG"] = "preserved"

    lane = ExternalPythonLane(
        python=sys.executable,
        worker_script=worker_script,
        worker_args=("--mode", "test"),
        env=polluted_env,
        startup_timeout_s=15.0,
        call_timeout_s=5.0,
    )
    assert lane.mode == "external_python"
    with lane:
        assert lane.is_alive
        assert lane.ready_meta["script"] == "external_echo_worker"
        assert lane.ready_meta["pid"] != os.getpid()

        res = lane.call(
            {"hand": np.array([1.0, 2.0, 3.0], dtype=np.float32)},
            meta={"log_stderr": "hello-from-child"},
            reset=True,
        )
        assert np.allclose(res.arrays["hand"], [3.0, 6.0, 9.0])
        assert res.meta["reset"] is True
        assert res.meta["has_pythonpath"] is False
        assert res.meta["has_pythonhome"] is False
        assert res.meta["has_teleop_site"] is False
        assert res.meta["custom_env"] == "preserved"
        assert res.meta["argv"] == ["--mode", "test"]

        # Wait briefly for stderr drainer thread to capture the line
        deadline = time.monotonic() + 1.0
        while "worker-stderr:hello-from-child" not in lane.stderr_tail and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "worker-stderr:hello-from-child" in lane.stderr_tail

        # Remote error does not kill worker
        with pytest.raises(LaneRemoteError, match="bad-hand-frame"):
            lane.call({"hand": np.array([0.0], dtype=np.float32)}, meta={"raise_error": "bad-hand-frame"})
        assert lane.is_alive

        # Crash surfaces as LaneClosedError and includes stderr diagnostics
        with pytest.raises(LaneClosedError) as exc_info:
            lane.call({"hand": np.array([0.0], dtype=np.float32)}, meta={"crash": True})
        # Give stderr thread a moment if needed, or verify it captured stderr
        assert not lane.is_alive
        assert "ExternalPythonLane" in str(exc_info.value)
