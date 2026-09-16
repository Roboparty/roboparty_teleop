"""Synchronous JSON-line client for the standalone HHTools live worker."""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES
from ..processors.pico_motion import pico_pose_arrays
from ..processors.rp1_fk import RP1_24DOF_JOINT_NAMES

WORKER_SCRIPT = Path(__file__).with_name("hhtools_worker.py")

# Teleop launch scripts prepend the 3.10 XRobot/GMR site-packages for
# xrobotoolkit_sdk. The HHTools interpreter must not inherit that path.
_WORKER_ENV_DROP = ("PYTHONPATH", "PYTHONHOME", "TELEOP_PYTHON_SITE")


def hhtools_worker_env(source: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an env for ``HHTOOLS_PYTHON`` without teleop site-packages."""

    env = dict(os.environ if source is None else source)
    for key in _WORKER_ENV_DROP:
        env.pop(key, None)
    return env


def parse_worker_line(line: str) -> dict[str, Any] | None:
    """Return a JSON object from a worker stdout line, or None to skip."""

    text = line.strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


class HHToolsWorkerClient:
    """Start ``HHTOOLS_PYTHON`` and exchange latest-frame retarget requests."""

    def __init__(
        self,
        *,
        python: str,
        robot: str,
        calibration: str,
        calibration_reference: str = "pico",
        human_height: float = 1.75,
        apply_feet_stabilizer: bool = False,
        clip_floor_snap: bool = False,
        foot_clamp_anti_float: bool = False,
        foot_clamp_anti_penetration: bool = False,
        persist_ik_solver: bool = True,
        timeout_ms: float = 200.0,
        startup_timeout_ms: float = 120000.0,
        framerate: float = 50.0,
        ik_iterations: int = 24,
        warmup_frames: int = 8,
        rest_pose: str = "bind",
        joint_names: tuple[str, ...] | None = None,
    ) -> None:
        self.python = str(Path(python).expanduser())
        self.robot = str(robot)
        self.calibration = str(Path(calibration).expanduser())
        self.calibration_reference = str(calibration_reference)
        self.human_height = float(human_height)
        self.apply_feet_stabilizer = bool(apply_feet_stabilizer)
        self.clip_floor_snap = bool(clip_floor_snap)
        self.foot_clamp_anti_float = bool(foot_clamp_anti_float)
        self.foot_clamp_anti_penetration = bool(foot_clamp_anti_penetration)
        self.persist_ik_solver = bool(persist_ik_solver)
        self.timeout_s = float(timeout_ms) / 1000.0
        self.startup_timeout_s = float(startup_timeout_ms) / 1000.0
        self.framerate = float(framerate)
        self.ik_iterations = int(ik_iterations)
        self.warmup_frames = int(warmup_frames)
        self.rest_pose = str(rest_pose)
        self.joint_names = tuple(joint_names) if joint_names is not None else RP1_24DOF_JOINT_NAMES
        self._process: subprocess.Popen[str] | None = None
        self._seq = 0
        self._reset_pending = True
        self._started = False
        self._stderr_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._process is not None:
            return
        python = self.python
        if not Path(python).is_file():
            resolved = shutil.which(python)
            if resolved is None:
                raise FileNotFoundError(f"HHTools python interpreter not found: {self.python}")
            python = resolved
        if not WORKER_SCRIPT.is_file():
            raise FileNotFoundError(f"HHTools worker script not found: {WORKER_SCRIPT}")
        command = [
            python,
            "-E",
            "-u",
            str(WORKER_SCRIPT),
            "--robot",
            self.robot,
            "--calibration",
            self.calibration,
            "--calibration-reference",
            self.calibration_reference,
            "--human-height",
            str(self.human_height),
            "--framerate",
            str(self.framerate),
            "--ik-iterations",
            str(self.ik_iterations),
            "--warmup-frames",
            str(self.warmup_frames),
            "--rest-pose",
            self.rest_pose,
            "--joint-names",
            ",".join(self.joint_names),
        ]
        if self.apply_feet_stabilizer:
            command.append("--apply-feet-stabilizer")
        if self.clip_floor_snap:
            command.append("--clip-floor-snap")
        if self.foot_clamp_anti_float:
            command.append("--foot-clamp-anti-float")
        if self.foot_clamp_anti_penetration:
            command.append("--foot-clamp-anti-penetration")
        if self.persist_ik_solver:
            command.append("--persist-ik-solver")
        else:
            command.append("--no-persist-ik-solver")
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=hhtools_worker_env(),
        )
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            name="hhtools-worker-stderr",
            daemon=True,
        )
        self._stderr_thread.start()
        ready = self._read_message(timeout_s=self.startup_timeout_s)
        if ready.get("type") != "ready":
            self.close()
            raise RuntimeError(f"HHTools worker failed to start: {ready}")
        self._started = True
        self._reset_pending = True

    def _drain_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for line in process.stderr:
                sys.stderr.write(f"[hhtools] {line}")
        except Exception:
            return

    def _require_process(self) -> subprocess.Popen[str]:
        if self._process is None:
            self.start()
        process = self._process
        if process is None or process.poll() is not None:
            stderr = ""
            if process is not None and process.stderr is not None:
                try:
                    stderr = process.stderr.read()
                except Exception:
                    stderr = ""
            raise RuntimeError(
                f"HHTools worker exited (code={None if process is None else process.returncode}): {stderr[-2000:]}"
            )
        return process

    def _send(self, payload: Mapping[str, Any]) -> None:
        process = self._require_process()
        if process.stdin is None:
            raise RuntimeError("HHTools worker stdin is closed")
        process.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        process.stdin.flush()

    def _read_message(self, *, timeout_s: float) -> dict[str, Any]:
        process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("HHTools worker is not running")
        deadline = timeout_s
        stdout = process.stdout
        while True:
            if process.poll() is not None:
                stderr = ""
                if process.stderr is not None:
                    try:
                        stderr = process.stderr.read()
                    except Exception:
                        stderr = ""
                raise RuntimeError(f"HHTools worker exited during wait: {stderr[-2000:]}")
            ready, _, _ = select.select([stdout], [], [], max(0.0, deadline))
            if not ready:
                raise TimeoutError(f"HHTools worker timed out after {timeout_s:.3f}s")
            line = stdout.readline()
            if not line:
                raise RuntimeError("HHTools worker closed stdout")
            payload = parse_worker_line(line)
            if payload is None:
                text = line.strip()
                if text:
                    sys.stderr.write(f"[hhtools][stdout] {text}\n")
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
        timeout = self.startup_timeout_s if reset or not self._started else self.timeout_s
        message = self._read_message(timeout_s=timeout)
        if message.get("type") == "error":
            raise RuntimeError(str(message.get("message") or "HHTools worker error"))
        if message.get("type") != "result" or int(message.get("seq", -1)) != seq:
            raise RuntimeError(f"unexpected HHTools worker reply: {message}")
        qpos = np.asarray(message.get("qpos"), dtype=np.float64).reshape(-1)
        expected = 7 + len(self.joint_names)
        if qpos.size != expected:
            raise ValueError(f"HHTools worker qpos must contain {expected} values; got {qpos.size}")
        scaled: dict[str, list[np.ndarray]] = {}
        names = tuple(message.get("scaled_names") or ())
        scaled_positions = message.get("scaled_positions") or ()
        scaled_quaternions = message.get("scaled_quaternions_wxyz") or ()
        for name, position, quaternion in zip(names, scaled_positions, scaled_quaternions):
            if name not in BODY_JOINT_NAMES:
                continue
            scaled[str(name)] = [
                np.asarray(position, dtype=np.float64).reshape(3),
                np.asarray(quaternion, dtype=np.float64).reshape(4),
            ]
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
            process.terminate()
            process.wait(timeout=2.0)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
            if process.stderr is not None:
                try:
                    sys.stderr.write(process.stderr.read())
                except Exception:
                    pass
