"""ROS 2 Humble probe subprocess supervisor, DDS/NIC self-healing, and takeover_stop RPC."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from typing import Any, Callable
import uuid
import xml.etree.ElementTree as ET

from ..config import AppConfig


@dataclass
class RecordingStatusFact:
    state: str = "unknown"  # unknown | idle | starting | recording | saving | error
    result: str = ""  # "" | saved | incomplete
    error: str = ""
    elapsed_seconds: float = 0.0
    session_id: str = ""
    path: str = ""
    request_id: str = ""
    missing_topics: list[str] = field(default_factory=list)
    counts_final: bool = False
    received_mono: float | None = None
    probe_available: bool = False
    probe_error: str = ""


def read_dds_whitelist_ips(profile_path: Path | None) -> tuple[str, ...]:
    """Extract IPv4 addresses listed in FastDDS <interfaceWhiteList>."""
    if profile_path is None or not profile_path.is_file():
        return ()
    try:
        root = ET.parse(profile_path).getroot()
    except (OSError, ET.ParseError):
        return ()
    ips: list[str] = []
    seen: set[str] = set()
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "interfaceWhiteList":
            continue
        for child in elem:
            if child.tag.rsplit("}", 1)[-1] != "address":
                continue
            addr = (child.text or "").strip()
            if addr and addr not in seen:
                seen.add(addr)
                ips.append(addr)
    return tuple(ips)


def local_ip_bindable(ip: str) -> bool:
    """Return True iff *ip* is currently assigned to a local interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((ip, 0))
        return True
    except OSError:
        return False


def nic_carrier_snapshot(net_root: Path = Path("/sys/class/net")) -> tuple[tuple[str, str], ...]:
    """Snapshot per-NIC carrier_changes counters (excluding loopback) to detect link flaps."""
    if not net_root.is_dir():
        return ()
    entries: list[tuple[str, str]] = []
    try:
        ifaces = sorted(net_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return ()
    for iface in ifaces:
        if iface.name == "lo":
            continue
        cc_file = iface / "carrier_changes"
        try:
            entries.append((iface.name, cc_file.read_text(encoding="utf-8").strip()))
        except OSError:
            continue
    return tuple(entries)


class RosProbeSupervisor:
    """Supervises the isolated ROS 2 Humble probe subprocess, NIC/DDS recovery, and takeover_stop RPC."""

    def __init__(
        self,
        config: AppConfig,
        on_status: Callable[[RecordingStatusFact], None],
        *,
        is_board_active: Callable[[], bool],
        check_interval_s: float = 0.5,
        restart_cooldown_s: float = 2.0,
        stale_respawn_s: float = 8.0,
        net_state_fn: Callable[[], tuple[bool, tuple[tuple[str, str], ...]]] | None = None,
        popen_factory: Callable[..., subprocess.Popen[bytes]] | None = None,
    ) -> None:
        self.config = config
        self._on_status = on_status
        self._is_board_active = is_board_active
        self.status = RecordingStatusFact()
        self._proc: subprocess.Popen[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._takeover_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._watch_task: asyncio.Task[None] | None = None
        self._probe_lock: asyncio.Lock | None = None
        self._stopping = False
        self._check_interval_s = max(0.05, check_interval_s)
        self._restart_cooldown_s = max(0.05, restart_cooldown_s)
        self._stale_respawn_s = max(0.1, stale_respawn_s)
        self._net_state_fn = net_state_fn
        self._popen_factory = popen_factory or subprocess.Popen
        self._whitelist_ips: tuple[str, ...] = ()
        self._spawn_mono = 0.0
        self._spawn_net: tuple[bool, tuple[tuple[str, str], ...]] = (True, ())
        self._permanent_unavailable = False

    def is_fresh(self, now: float | None = None) -> bool:
        received = self.status.received_mono
        if received is None:
            return False
        current = time.monotonic() if now is None else now
        return (current - received) <= self.config.status_timeout_s

    def current_status(self) -> RecordingStatusFact:
        s = self.status
        if not self.is_fresh():
            return replace(s, state="unknown", missing_topics=list(s.missing_topics))
        return s

    def _resolve_dds_profile(self) -> Path | None:
        env_profile = os.environ.get("FASTRTPS_DEFAULT_PROFILES_FILE", "").strip()
        if env_profile:
            return Path(env_profile)
        default_dds = self.config.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
        return default_dds if default_dds.is_file() else None

    def _get_net_state(self) -> tuple[bool, tuple[tuple[str, str], ...]]:
        if self._net_state_fn is not None:
            return self._net_state_fn()
        ips = self._whitelist_ips
        ips_ready = all(local_ip_bindable(ip) for ip in ips) if ips else True
        return ips_ready, nic_carrier_snapshot()

    def _fail_takeover_waiters(self, reason: str) -> None:
        if not self._takeover_waiters:
            return
        pending = list(self._takeover_waiters.values())
        self._takeover_waiters.clear()
        for fut in pending:
            if not fut.done():
                fut.set_result({"ok": False, "error": reason})

    async def start(self) -> None:
        self._stopping = False
        self._loop = asyncio.get_running_loop()
        self._probe_lock = asyncio.Lock()
        self._spawn_probe()
        if self._watch_task is None or self._watch_task.done():
            self._watch_task = asyncio.create_task(self._freshness_loop(), name="rp-ros-probe-freshness")

    @staticmethod
    def _terminate_proc_sync(proc: subprocess.Popen[bytes]) -> None:
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write((json.dumps({"cmd": "shutdown"}) + "\n").encode("utf-8"))
                proc.stdin.flush()
        except OSError:
            pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    async def stop(self) -> None:
        self._stopping = True
        self._fail_takeover_waiters("ROS 探针已停止, 无法完成接管停止; 请在板端确认")
        if self._watch_task is not None and not self._watch_task.done():
            self._watch_task.cancel()
            try:
                await self._watch_task
            except asyncio.CancelledError:
                pass
        self._watch_task = None
        proc = self._proc
        self._proc = None
        if proc is not None:
            await asyncio.to_thread(self._terminate_proc_sync, proc)

    async def _restart_probe(self, *, expected_proc: subprocess.Popen[bytes] | None = None) -> bool:
        if self._stopping or self._loop is None or self._takeover_waiters:
            return False
        if self._probe_lock is None:
            self._probe_lock = asyncio.Lock()
        async with self._probe_lock:
            if self._stopping or self._loop is None or self._takeover_waiters:
                return False
            old_proc = self._proc
            # A second recovery trigger may have queued while the first one
            # waited for this lock. Do not kill the replacement process.
            if old_proc is not expected_proc:
                return False
            if self.is_fresh() and old_proc is not None and old_proc.poll() is None:
                return False
            self._proc = None
            if old_proc is not None:
                await asyncio.to_thread(self._terminate_proc_sync, old_proc)
            if self._stopping:
                return False
            self._spawn_probe()
            return True

    def _spawn_probe(self) -> None:
        worker = Path(__file__).with_name("probe_worker.py").resolve()
        ros_env_sh = (self.config.teleop_dir / "scripts" / "ros_environment.sh").resolve()
        dds_profile = self._resolve_dds_profile()
        self._whitelist_ips = read_dds_whitelist_ips(dds_profile)
        self._spawn_mono = time.monotonic()
        self._spawn_net = self._get_net_state()
        self._permanent_unavailable = False

        if not Path(self.config.ros_setup_local).is_file():
            self._permanent_unavailable = True
            self.status.probe_available = False
            self.status.probe_error = f"未找到本机 ROS 2 setup: {self.config.ros_setup_local}"
            self._on_status(self.current_status())
            return

        script = (
            f'set -euo pipefail; '
            f'source "{ros_env_sh}"; '
            f'rp_source_ros "{self.config.teleop_dir}"; '
            f'exec /usr/bin/python3 -u "{worker}"'
        )
        env = dict(os.environ)
        for key in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"):
            env.pop(key, None)
        env["ROS_DOMAIN_ID"] = self.config.robot.domain_id
        env["ROS_LOCALHOST_ONLY"] = "0"
        env["RMW_IMPLEMENTATION"] = self.config.robot.rmw_implementation
        if self.config.capture_setup:
            env["CAPTURE_SETUP"] = self.config.capture_setup
        if "FASTRTPS_DEFAULT_PROFILES_FILE" not in env and dds_profile is not None:
            env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(dds_profile)

        try:
            proc = self._popen_factory(
                ["bash", "-c", script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                env=env,
            )
        except OSError as exc:
            self.status.probe_available = False
            self.status.probe_error = f"无法启动 ROS 探针: {exc}"
            self._on_status(self.current_status())
            return

        self._proc = proc
        stderr_tail: deque[str] = deque(maxlen=64)
        stderr_thread = threading.Thread(
            target=self._stderr_reader_thread,
            args=(proc, stderr_tail),
            name="rp-ros-probe-stderr",
            daemon=True,
        )
        stderr_thread.start()
        threading.Thread(
            target=self._reader_thread,
            args=(proc, stderr_tail, stderr_thread),
            name="rp-ros-probe-reader",
            daemon=True,
        ).start()

    @staticmethod
    def _stderr_reader_thread(proc: subprocess.Popen[bytes], tail: deque[str]) -> None:
        stream = proc.stderr
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    tail.append(line)
        except (OSError, ValueError):
            pass

    def _reader_thread(
        self,
        proc: subprocess.Popen[bytes],
        stderr_tail: deque[str],
        stderr_thread: threading.Thread,
    ) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and self._loop is not None:
                    self._loop.call_soon_threadsafe(self._handle_probe_message, proc, msg)
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            stderr_thread.join(timeout=0.5)
            stderr_text = "\n".join(stderr_tail).strip()
            if self._loop is not None:
                try:
                    self._loop.call_soon_threadsafe(self._on_probe_exit, proc, stderr_text)
                except RuntimeError:
                    pass

    def _handle_probe_message(self, proc: subprocess.Popen[bytes], msg: dict[str, Any]) -> None:
        if proc is not self._proc:
            return
        kind = msg.get("type")
        if kind == "ready":
            self.status.probe_available = True
            self.status.probe_error = ""
            self._on_status(self.current_status())
            return
        if kind == "unavailable":
            self._permanent_unavailable = True
            self.status.probe_available = False
            self.status.probe_error = str(msg.get("reason") or "ROS 录制接口不可用")
            self._on_status(self.current_status())
            return
        if kind == "status":
            self.status = RecordingStatusFact(
                state=str(msg.get("state") or "unknown"),
                result=str(msg.get("result") or ""),
                error=str(msg.get("error") or ""),
                elapsed_seconds=float(msg.get("elapsed_seconds") or 0.0),
                session_id=str(msg.get("session_id") or ""),
                path=str(msg.get("path") or ""),
                request_id=str(msg.get("request_id") or ""),
                missing_topics=list(msg.get("missing_topics") or []),
                counts_final=bool(msg.get("counts_final")),
                received_mono=time.monotonic(),
                probe_available=True,
                probe_error="",
            )
            self._on_status(self.status)
            return
        if kind == "takeover_result":
            req_id = str(msg.get("id") or "")
            fut = self._takeover_waiters.pop(req_id, None)
            if fut is not None and not fut.done():
                fut.set_result(msg)

    def _on_probe_exit(self, proc: subprocess.Popen[bytes], stderr_text: str) -> None:
        if proc is not self._proc:
            return
        self._proc = None
        self.status.probe_available = False
        if not self.status.probe_error:
            self.status.probe_error = stderr_text.splitlines()[-1] if stderr_text else "ROS 探针已退出"
        self._fail_takeover_waiters("ROS 探针已退出, 接管停止结果未知; 请刷新状态或在板端确认")
        self._on_status(self.current_status())

    def _recovery_signals(self, now: float) -> tuple[bool, subprocess.Popen[bytes] | None, float, bool, bool]:
        ips_ready, carrier = self._get_net_state()
        proc = self._proc
        age = now - self._spawn_mono
        proc_dead = proc is None or proc.poll() is not None
        net_changed = (not self._spawn_net[0]) or (carrier != self._spawn_net[1])
        return ips_ready, proc, age, proc_dead, net_changed

    async def _maybe_recover_probe(self, now: float) -> None:
        if self._stopping or self._permanent_unavailable or self._takeover_waiters:
            return
        ips_ready, proc, age, proc_dead, net_changed = self._recovery_signals(now)

        if proc_dead:
            if age >= self._restart_cooldown_s:
                await self._restart_probe(expected_proc=proc)
            return

        if not ips_ready:
            return

        if net_changed and age >= min(1.0, self._restart_cooldown_s):
            await self._restart_probe(expected_proc=proc)
            return

        if self._is_board_active() and age >= self._stale_respawn_s:
            await self._restart_probe(expected_proc=proc)

    async def recover_after_board_active(self) -> None:
        if (
            self._loop is None
            or self._stopping
            or self._permanent_unavailable
            or self._takeover_waiters
            or self.current_status().state != "unknown"
        ):
            return
        ips_ready, proc, age, proc_dead, net_changed = self._recovery_signals(time.monotonic())
        if not ips_ready:
            return
        if proc_dead or net_changed or age >= self._restart_cooldown_s:
            await self._restart_probe(expected_proc=proc)

    async def _freshness_loop(self) -> None:
        was_fresh = False
        while True:
            await asyncio.sleep(self._check_interval_s)
            now = time.monotonic()
            fresh = self.is_fresh(now)
            if was_fresh and not fresh:
                self._on_status(self.current_status())
            was_fresh = fresh
            if not fresh:
                await self._maybe_recover_probe(now)

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None or not self.status.probe_available:
            return False, "ROS 探针不可用, 无法接管停止; 请在板端处理"
        fact = self.current_status()
        if (
            not session_id
            or (fact.session_id, fact.request_id) != (session_id, request_id)
            or fact.state not in ("starting", "recording")
        ):
            return False, "板端录制会话已变化或状态未知, 请刷新状态"
        req_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._takeover_waiters[req_id] = fut
        try:
            command = {"cmd": "takeover_stop", "id": req_id, "session_id": session_id, "request_id": request_id}
            proc.stdin.write((json.dumps(command) + "\n").encode("utf-8"))
            proc.stdin.flush()
            res = await asyncio.wait_for(fut, timeout=20.0)
        except (OSError, asyncio.TimeoutError):
            return False, "接管停止请求超时或通信失败, 请刷新状态或在板端确认"
        finally:
            self._takeover_waiters.pop(req_id, None)
        return bool(res.get("ok")), str(res.get("error") or ("已发送接管停止" if res.get("ok") else "板端拒绝接管停止"))
