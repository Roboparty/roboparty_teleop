"""Synchronous JSON-line client for the standalone FRAX live worker."""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES
from ..processors.pico_motion import pico_pose_arrays
from .hhtools_client import hhtools_worker_env, parse_worker_line

WORKER_SCRIPT = Path(__file__).with_name("frax_worker.py")


class FraxWorkerClient:
    """Start ``FRAX_PYTHON`` and exchange latest-frame retarget requests.

    The worker runs one differential-IK step per request. The first request
    after start or tracking loss converges onto the frame, so it uses the
    startup timeout.
    """

    def __init__(
        self,
        *,
        python: str,
        worker_options: Mapping[str, Any],
        joint_names: tuple[str, ...],
        timeout_ms: float = 200.0,
        startup_timeout_ms: float = 120000.0,
    ) -> None:
        self.python = str(Path(python).expanduser())
        self.joint_names = tuple(str(name) for name in joint_names)
        self.worker_options = {**dict(worker_options), "joint_names": list(self.joint_names)}
        self.timeout_s = float(timeout_ms) / 1000.0
        self.startup_timeout_s = float(startup_timeout_ms) / 1000.0
        self.ready_info: dict[str, Any] = {}
        self.last_result: dict[str, Any] = {}
        self._process: subprocess.Popen[str] | None = None
        self._stderr_thread: threading.Thread | None = None
        self._seq = 0
        self._reset_pending = True
        self._stdout_buffer = b""

    def command(self) -> list[str]:
        python = self.python
        if not Path(python).is_file():
            resolved = shutil.which(python)
            if resolved is None:
                raise FileNotFoundError(f"FRAX python interpreter not found: {self.python}")
            python = resolved
        if not WORKER_SCRIPT.is_file():
            raise FileNotFoundError(f"FRAX worker script not found: {WORKER_SCRIPT}")
        options = json.dumps(self.worker_options, separators=(",", ":"))
        return [python, "-E", "-u", str(WORKER_SCRIPT), "--config-json", options]

    def start(self) -> None:
        if self._process is not None:
            return
        self._stdout_buffer = b""
        self._process = subprocess.Popen(
            self.command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=hhtools_worker_env(),
        )
        self._stderr_thread = threading.Thread(target=self._drain_stderr, name="frax-worker-stderr", daemon=True)
        self._stderr_thread.start()
        try:
            ready = self._read_message(timeout_s=self.startup_timeout_s)
        except Exception:
            self.close()
            raise
        if ready.get("type") != "ready":
            self.close()
            raise RuntimeError(f"FRAX worker failed to start: {ready.get('message', ready)}")
        if tuple(ready.get("dof_names") or ()) != self.joint_names:
            self.close()
            raise RuntimeError("FRAX worker joint order does not match the configured joint_names")
        self.ready_info = ready
        self._reset_pending = True

    def _drain_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for line in process.stderr:
                sys.stderr.write(f"[frax] {line}")
        except Exception:
            return

    def _exited_error(self, process: subprocess.Popen[str] | None, context: str) -> RuntimeError:
        code = None if process is None else process.poll()
        return RuntimeError(f"FRAX worker exited {context} (code={code}); see [frax] stderr lines")

    def _send(self, payload: Mapping[str, Any]) -> None:
        if self._process is None:
            self.start()
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None:
            raise self._exited_error(process, "before a request")
        process.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        process.stdin.flush()

    def _read_line(self, process: subprocess.Popen[str], deadline: float, timeout_s: float) -> str:
        # Read the pipe's fd directly: a buffered readline() can pull a second
        # line into Python's buffer, where select() would never see it.
        fd = process.stdout.fileno()  # type: ignore[union-attr]
        while b"\n" not in self._stdout_buffer:
            ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                if process.poll() is not None:
                    raise self._exited_error(process, "during a wait")
                raise TimeoutError(f"FRAX worker timed out after {timeout_s:.3f}s")
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                raise self._exited_error(process, "and closed stdout")
            self._stdout_buffer += chunk
        line, _, self._stdout_buffer = self._stdout_buffer.partition(b"\n")
        return line.decode("utf-8", errors="replace")

    def _read_message(self, *, timeout_s: float) -> dict[str, Any]:
        process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("FRAX worker is not running")
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            line = self._read_line(process, deadline, timeout_s)
            payload = parse_worker_line(line)
            if payload is None:
                text = line.strip()
                if text:
                    sys.stderr.write(f"[frax][stdout] {text}\n")
                continue
            return payload

    def retarget(self, aligned_poses: Mapping[str, Any]) -> tuple[np.ndarray, dict[str, list[np.ndarray]]]:
        positions, quaternions = pico_pose_arrays(aligned_poses)
        self._seq += 1
        seq = self._seq
        reset = self._reset_pending
        self._send(
            {
                "type": "retarget",
                "seq": seq,
                "reset": reset,
                "positions": positions.tolist(),
                "quaternions_wxyz": quaternions.tolist(),
            }
        )
        message = self._read_message(timeout_s=self.startup_timeout_s if reset else self.timeout_s)
        if message.get("type") == "error":
            raise RuntimeError(str(message.get("message") or "FRAX worker error"))
        if message.get("type") != "result" or int(message.get("seq", -1)) != seq:
            raise RuntimeError(f"unexpected FRAX worker reply: {message}")
        qpos = np.asarray(message.get("qpos"), dtype=np.float64).reshape(-1)
        if qpos.size != 7 + len(self.joint_names):
            raise ValueError(f"FRAX worker qpos must contain {7 + len(self.joint_names)} values; got {qpos.size}")
        scaled: dict[str, list[np.ndarray]] = {}
        for name, position, quaternion in zip(
            message.get("scaled_names") or (),
            message.get("scaled_positions") or (),
            message.get("scaled_quaternions_wxyz") or (),
        ):
            if name in BODY_JOINT_NAMES:
                scaled[str(name)] = [
                    np.asarray(position, dtype=np.float64).reshape(3),
                    np.asarray(quaternion, dtype=np.float64).reshape(4),
                ]
        self.last_result = {key: message.get(key) for key in ("solve_ms", "qp_iters", "converge_iters", "floor_z")}
        self._reset_pending = False
        return qpos, scaled

    def on_tracking_lost(self) -> None:
        self._reset_pending = True

    def close(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        try:
            if process.stdin is not None and process.poll() is None:
                process.stdin.write(json.dumps({"type": "shutdown"}) + "\n")
                process.stdin.flush()
        except Exception:
            pass
        try:
            process.wait(timeout=2.0)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=2.0)
            except Exception:
                pass
