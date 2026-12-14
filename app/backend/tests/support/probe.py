"""Fake ROS probe processes: each spawn runs an inline Python script speaking the probe protocol."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import textwrap
from typing import Any

from rp_app.config import AppConfig, load_config
from rp_app.robotlink import RobotLinkService

_STDIN_WATCHER = """
import json, sys, threading
stop = threading.Event()
def reader():
    for line in sys.stdin:
        if "shutdown" in line:
            break
    stop.set()
threading.Thread(target=reader, daemon=True).start()
print(json.dumps({"type": "ready"}), flush=True)
"""

# Reports ready, then never publishes status (e.g. started before the robot NIC was up).
SILENT_PROBE = textwrap.dedent("""
    import json, sys
    print(json.dumps({"type": "ready"}), flush=True)
    for line in sys.stdin:
        if "shutdown" in line:
            break
""")


def idle_probe(*, stderr_lines: int = 0) -> str:
    """A healthy probe streaming ``idle`` status, optionally flooding stderr first."""
    noise = (
        f"for _ in range({stderr_lines}):\n"
        "    sys.stderr.write('sequence size exceeds remaining buffer\\n')\n"
        "sys.stderr.flush()\n"
    )
    stream = (
        "while not stop.is_set():\n"
        "    print(json.dumps({'type': 'status', 'state': 'idle'}), flush=True)\n"
        "    stop.wait(0.05)\n"
    )
    return _STDIN_WATCHER + noise + stream


def probe_config(tmp_path: Path, **overrides: Any) -> AppConfig:
    """Production-mode config with a dummy ROS setup so the real probe supervisor can spawn."""
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    return replace(load_config(mock_mode=False, data_dir=tmp_path), ros_setup_local=str(ros_setup), **overrides)


def scripted_popen(scripts: list[str], spawned_pids: list[int]) -> Callable[..., subprocess.Popen[bytes]]:
    """Replace subprocess.Popen so the n-th probe spawn runs ``scripts[n]`` (the last one repeats)."""
    calls = 0

    def popen(_argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        nonlocal calls
        script = scripts[min(calls, len(scripts) - 1)]
        calls += 1
        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", script],
            stdin=kwargs.get("stdin"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            bufsize=kwargs.get("bufsize", 0),
        )
        spawned_pids.append(proc.pid)
        return proc

    return popen


def probe_service(
    cfg: AppConfig,
    scripts: list[str],
    *,
    net_state: Callable[[], tuple[bool, tuple[tuple[str, str], ...]]] = lambda: (True, ()),
    **kwargs: Any,
) -> tuple[RobotLinkService, list[int]]:
    """A real RobotLinkService whose probe spawns the given scripts; returns it with the spawned pids."""
    spawned: list[int] = []
    kwargs.setdefault("on_status", lambda _fact: None)
    svc = RobotLinkService(
        cfg,
        kwargs.pop("on_status"),
        net_state_fn=net_state,
        popen_factory=scripted_popen(scripts, spawned),
        **kwargs,
    )
    return svc, spawned
