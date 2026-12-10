"""B4 RobotLinkService: ROS 2 Humble probe manager, SSH disk/session queries, and robot Trigger controls."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid
import xml.etree.ElementTree as ET

from ..config import AppConfig
from .board_services import BoardServiceManager, BoardServiceOutcome, BoardSessionFact, validate_password
from .control import (
    ACCEPTED_SERVICES,
    ACCEPTED_NOTE,
    CONTROL_BY_ID,
    SERVICE_LABELS,
    SUCCESS_MESSAGES,
    RobotControlOutcome,
    RobotControlStep,
    RobotTriggerClient,
    validate_host,
    validate_remote_path,
    validate_user,
)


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


@dataclass
class DiskUsage:
    board_gb: float | None
    local_gb: float
    checked_mono: float


class BaseRobotLinkService:
    """Common interface for real and mock B4 implementations."""

    def __init__(self, config: AppConfig, on_status: Callable[[RecordingStatusFact], None]) -> None:
        self.config = config
        self.on_status = on_status
        self.status = RecordingStatusFact()
        self.takeover_supported = False
        self.last_disk = DiskUsage(board_gb=None, local_gb=self._local_free_gb(), checked_mono=0.0)
        self.board_sessions = BoardSessionFact(sessions={s: False for s in config.robot.sessions})

    def _local_free_gb(self) -> float:
        target = self.config.local_recordings_dir
        probe = target if target.exists() else self.config.repo_root
        try:
            usage = shutil.disk_usage(probe)
            return round(usage.free / (1024**3), 1)
        except OSError:
            return 0.0

    def current_status(self) -> RecordingStatusFact:
        s = self.status
        if s.received_mono is None or (time.monotonic() - s.received_mono) > self.config.status_timeout_s:
            return RecordingStatusFact(
                state="unknown",
                result=s.result,
                error=s.error,
                elapsed_seconds=s.elapsed_seconds,
                session_id=s.session_id,
                path=s.path,
                request_id=s.request_id,
                missing_topics=list(s.missing_topics),
                counts_final=s.counts_final,
                received_mono=s.received_mono,
                probe_available=s.probe_available,
                probe_error=s.probe_error,
            )
        return s

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    async def refresh_disk(self) -> DiskUsage:
        raise NotImplementedError

    async def execute_control(self, action_id: str) -> RobotControlOutcome:
        raise NotImplementedError

    async def check_board_services(self) -> BoardSessionFact:
        raise NotImplementedError

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        raise NotImplementedError

    async def stop_board_services(self, *, before_stop: Callable[[BoardSessionFact], None]) -> BoardServiceOutcome:
        raise NotImplementedError

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        raise NotImplementedError


def _read_dds_whitelist_ips(profile_path: Path | None) -> tuple[str, ...]:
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


def _local_ip_bindable(ip: str) -> bool:
    """Return True iff *ip* is currently assigned to a local interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((ip, 0))
        return True
    except OSError:
        return False


def _nic_carrier_snapshot(net_root: Path = Path("/sys/class/net")) -> tuple[tuple[str, str], ...]:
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


class RobotLinkService(BaseRobotLinkService):
    """Real B4 implementation: ROS 2 Humble probe subprocess + SSH df/screen + whitelisted controls."""

    def __init__(
        self,
        config: AppConfig,
        on_status: Callable[[RecordingStatusFact], None],
        *,
        trigger_client: RobotTriggerClient | None = None,
        board_service_manager: BoardServiceManager | None = None,
        probe_check_interval_s: float = 0.5,
        probe_restart_cooldown_s: float = 2.0,
        probe_stale_respawn_s: float = 8.0,
        net_state_fn: Callable[[], tuple[bool, tuple[tuple[str, str], ...]]] | None = None,
    ) -> None:
        super().__init__(config, on_status)
        self.trigger_client = trigger_client or RobotTriggerClient(config.robot)
        self.board_service_manager = board_service_manager or BoardServiceManager(
            config.robot,
            log_dir=config.data_dir / "logs",
        )
        self._proc: subprocess.Popen[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._takeover_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._watch_task: asyncio.Task[None] | None = None
        self._probe_lock: asyncio.Lock | None = None
        self._stopping: bool = False
        self._probe_check_interval_s = max(0.05, probe_check_interval_s)
        self._probe_restart_cooldown_s = max(0.05, probe_restart_cooldown_s)
        self._probe_stale_respawn_s = max(0.1, probe_stale_respawn_s)
        self._net_state_fn = net_state_fn
        self._probe_whitelist_ips: tuple[str, ...] = ()
        self._probe_spawn_mono: float = 0.0
        self._probe_spawn_net: tuple[bool, tuple[tuple[str, str], ...]] = (True, ())
        self._probe_permanent_unavailable: bool = False
        self.takeover_supported = config.takeover_stop_enabled

    def _resolve_dds_profile(self) -> Path | None:
        env_profile = os.environ.get("FASTRTPS_DEFAULT_PROFILES_FILE", "").strip()
        if env_profile:
            return Path(env_profile)
        default_dds = self.config.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
        return default_dds if default_dds.is_file() else None

    def _get_net_state(self) -> tuple[bool, tuple[tuple[str, str], ...]]:
        if self._net_state_fn is not None:
            return self._net_state_fn()
        ips = self._probe_whitelist_ips
        ips_ready = all(_local_ip_bindable(ip) for ip in ips) if ips else True
        return ips_ready, _nic_carrier_snapshot()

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
            now = time.monotonic()
            fresh = (
                self.status.received_mono is not None
                and now - self.status.received_mono <= self.config.status_timeout_s
            )
            if fresh and old_proc is not None and old_proc.poll() is None:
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
        self._probe_whitelist_ips = _read_dds_whitelist_ips(dds_profile)
        self._probe_spawn_mono = time.monotonic()
        self._probe_spawn_net = self._get_net_state()
        self._probe_permanent_unavailable = False

        if not Path(self.config.ros_setup_local).is_file():
            self._probe_permanent_unavailable = True
            self.status.probe_available = False
            self.status.probe_error = f"未找到本机 ROS 2 setup: {self.config.ros_setup_local}"
            self.on_status(self.current_status())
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
            proc = subprocess.Popen(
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
            self.on_status(self.current_status())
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
            self.on_status(self.current_status())
            return
        if kind == "unavailable":
            self._probe_permanent_unavailable = True
            self.status.probe_available = False
            self.status.probe_error = str(msg.get("reason") or "ROS 录制接口不可用")
            self.on_status(self.current_status())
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
            self.on_status(self.status)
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
        self.on_status(self.current_status())

    async def _maybe_recover_probe(self, now: float) -> None:
        if self._stopping or self._probe_permanent_unavailable or self._takeover_waiters:
            return
        ips_ready, carrier = self._get_net_state()
        proc = self._proc
        age = now - self._probe_spawn_mono
        proc_dead = proc is None or proc.poll() is not None

        if proc_dead:
            if age >= self._probe_restart_cooldown_s:
                await self._restart_probe(expected_proc=proc)
            return

        if not ips_ready:
            return

        net_changed = (not self._probe_spawn_net[0]) or (carrier != self._probe_spawn_net[1])
        if net_changed and age >= min(1.0, self._probe_restart_cooldown_s):
            await self._restart_probe(expected_proc=proc)
            return

        if self.board_sessions.state in ("running", "partial") and age >= self._probe_stale_respawn_s:
            await self._restart_probe(expected_proc=proc)

    async def _freshness_loop(self) -> None:
        was_fresh = False
        while True:
            await asyncio.sleep(self._probe_check_interval_s)
            now = time.monotonic()
            fresh = self.status.received_mono is not None and (now - self.status.received_mono) <= self.config.status_timeout_s
            if was_fresh and not fresh:
                self.on_status(self.current_status())
            was_fresh = fresh
            if not fresh:
                await self._maybe_recover_probe(now)

    async def refresh_disk(self) -> DiskUsage:
        local_gb = self._local_free_gb()
        board_gb: float | None = self.last_disk.board_gb
        try:
            user = validate_user(self.config.robot.user)
            host = validate_host(self.config.robot.host)
            root = validate_remote_path(self.config.robot.remote_root)
            argv = [
                "ssh",
                "-p",
                str(self.config.robot.port),
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "ConnectTimeout=5",
                "--",
                f"{user}@{host}",
                f"df -Pk {shlex.quote(root)}",
            ]

            def _run_df() -> float | None:
                res = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=8, check=False)
                if res.returncode != 0:
                    return None
                for line in res.stdout.splitlines():
                    fields = line.split()
                    if len(fields) >= 6 and fields[0].startswith("/"):
                        return round(int(fields[3]) / (1024 * 1024), 1)
                return None

            val = await asyncio.to_thread(_run_df)
            if val is not None:
                board_gb = val
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

        self.last_disk = DiskUsage(board_gb=board_gb, local_gb=local_gb, checked_mono=time.monotonic())
        return self.last_disk

    async def execute_control(self, action_id: str) -> RobotControlOutcome:
        return await self.trigger_client.execute(action_id)

    async def _recover_probe_after_board_check(self, fact: BoardSessionFact) -> None:
        if (
            self._loop is None
            or self._stopping
            or self._probe_permanent_unavailable
            or self._takeover_waiters
            or fact.state not in ("running", "partial")
            or self.current_status().state != "unknown"
        ):
            return
        ips_ready, carrier = self._get_net_state()
        if not ips_ready:
            return
        age = time.monotonic() - self._probe_spawn_mono
        net_changed = (not self._probe_spawn_net[0]) or (carrier != self._probe_spawn_net[1])
        proc_dead = self._proc is None or self._proc.poll() is not None
        if proc_dead or net_changed or age >= self._probe_restart_cooldown_s:
            await self._restart_probe(expected_proc=self._proc)

    async def check_board_services(self) -> BoardSessionFact:
        fact = await self.board_service_manager.check_sessions()
        self.board_sessions = fact
        await self._recover_probe_after_board_check(fact)
        return fact

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        outcome, fact = await self.board_service_manager.start_services(ego=ego, password=password)
        self.board_sessions = fact
        await self._recover_probe_after_board_check(fact)
        return outcome

    async def stop_board_services(self, *, before_stop: Callable[[BoardSessionFact], None]) -> BoardServiceOutcome:
        def validate(fresh: BoardSessionFact) -> None:
            self.board_sessions = fresh
            before_stop(fresh)

        outcome, fact = await self.board_service_manager.stop_services(before_stop=validate)
        self.board_sessions = fact
        return outcome

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        if not self.takeover_supported:
            return False, "当前板端未启用网页接管停止, 请在板端处理"
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None or not self.status.probe_available:
            return False, "ROS 探针不可用, 无法接管停止; 请在板端处理"
        fact = self.current_status()
        if (not session_id or (fact.session_id, fact.request_id) != (session_id, request_id)
                or fact.state not in ("starting", "recording")):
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


class MockRobotLinkService(BaseRobotLinkService):
    """Hardware-free B4 adapter for --mock mode and automated tests."""

    def __init__(
        self,
        config: AppConfig,
        on_status: Callable[[RecordingStatusFact], None],
        *,
        fast: bool = False,
    ) -> None:
        super().__init__(config, on_status)
        self.fast = fast
        self.takeover_supported = True
        self._rec_started_mono: float | None = None
        self._ticker: asyncio.Task[None] | None = None
        self._next_save_result = "saved"
        self._next_missing_topics: list[str] = []
        self._connected = True
        self._mock_sessions: dict[str, bool] = {s: True for s in config.robot.sessions}
        self._mock_ssh_ok: bool = True
        self.board_sessions = BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=dict(self._mock_sessions),
            state="running",
            checked_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            message="模拟模式: 4 个板端 screen 会话运行中 (未连接实机)",
        )
        self.last_disk = DiskUsage(board_gb=18.4, local_gb=max(self._local_free_gb(), 42.0), checked_mono=time.monotonic())

    def _delay(self, s: float) -> float:
        return min(s, 0.03) if self.fast else s

    async def start(self) -> None:
        self.status = RecordingStatusFact(
            state="idle",
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)
        if self._ticker is None or self._ticker.done():
            self._ticker = asyncio.create_task(self._heartbeat_loop(), name="rp-mock-robot-heartbeat")

    async def stop(self) -> None:
        if self._ticker is not None and not self._ticker.done():
            self._ticker.cancel()
            try:
                await self._ticker
            except asyncio.CancelledError:
                pass
        self._ticker = None

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(0.25 if not self.fast else 0.04)
            if not self._connected:
                continue
            self.status.received_mono = time.monotonic()
            if self.status.state == "recording" and self._rec_started_mono is not None:
                self.status.elapsed_seconds = round(time.monotonic() - self._rec_started_mono, 2)

    async def simulate_start_recording(self, request_id: str) -> str:
        session_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
        self.status = RecordingStatusFact(
            state="starting",
            request_id=request_id,
            session_id="",
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)
        await asyncio.sleep(self._delay(0.35))
        self._rec_started_mono = time.monotonic()
        self.status = RecordingStatusFact(
            state="recording",
            request_id=request_id,
            session_id=session_id,
            path=f"{self.config.robot.remote_root}/{session_id}",
            elapsed_seconds=0.0,
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)
        return session_id

    async def simulate_stop_recording(self) -> None:
        elapsed = round(time.monotonic() - self._rec_started_mono, 2) if self._rec_started_mono else 0.0
        session_id = self.status.session_id
        request_id = self.status.request_id
        path = self.status.path
        self.status = RecordingStatusFact(
            state="saving",
            request_id=request_id,
            session_id=session_id,
            path=path,
            elapsed_seconds=elapsed,
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)
        await asyncio.sleep(self._delay(0.5))
        self._rec_started_mono = None
        result = self._next_save_result
        missing = list(self._next_missing_topics)
        self._next_save_result = "saved"
        self._next_missing_topics = []
        self.status = RecordingStatusFact(
            state="idle",
            result=result,
            error="保存时发生写入异常 (模拟)" if result == "incomplete" else "",
            request_id=request_id,
            session_id=session_id,
            path=path,
            elapsed_seconds=elapsed,
            missing_topics=missing,
            counts_final=result == "saved",
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)

    async def refresh_disk(self) -> DiskUsage:
        self.last_disk = DiskUsage(
            board_gb=self.last_disk.board_gb,
            local_gb=max(self._local_free_gb(), 42.0),
            checked_mono=time.monotonic(),
        )
        return self.last_disk

    async def execute_control(self, action_id: str) -> RobotControlOutcome:
        spec = CONTROL_BY_ID.get(action_id)
        if spec is None:
            raise ValueError(f"未知板端控制动作: {action_id}")
        await asyncio.sleep(self._delay(0.35))
        steps: list[RobotControlStep] = []
        for service in spec.services:
            label = SERVICE_LABELS.get(service, service)
            if service in ACCEPTED_SERVICES:
                steps.append(RobotControlStep(service=service, label=label, status="accepted", message=f"模拟受理 (未连接实机); {ACCEPTED_NOTE}"))
            else:
                steps.append(RobotControlStep(service=service, label=label, status="succeeded", message="模拟受理 (未连接实机)"))
        return RobotControlOutcome(
            action=spec.id,
            label=spec.label,
            status="succeeded",
            message=f"{SUCCESS_MESSAGES[spec.id]} (模拟模式, 未连接实机)",
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            steps=steps,
        )

    async def check_board_services(self) -> BoardSessionFact:
        await asyncio.sleep(self._delay(0.15))
        checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not self._mock_ssh_ok:
            self.board_sessions = BoardSessionFact(
                ssh_ok=False,
                sessions_known=False,
                sessions={},
                state="unknown",
                checked_at=checked_at,
                message="模拟模式: SSH 未连通",
            )
            return self.board_sessions
        alive = sum(1 for v in self._mock_sessions.values() if v)
        total = len(self._mock_sessions)
        if alive == 0:
            state = "stopped"
            msg = "模拟模式: SSH 已连通, 板端服务未启动"
        elif alive == total:
            state = "running"
            msg = f"模拟模式: SSH 已连通, {alive}/{total} 个板端 screen 会话运行中 (screen 不代表组件健康)"
        else:
            state = "partial"
            missing = [k for k, v in self._mock_sessions.items() if not v]
            msg = f"模拟模式: 仅部分会话在运行 (缺少: {', '.join(missing)})"
        self.board_sessions = BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=dict(self._mock_sessions),
            state=state,
            checked_at=checked_at,
            message=msg,
        )
        return self.board_sessions

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        validate_password(password)
        await asyncio.sleep(self._delay(0.35))
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not self._mock_ssh_ok:
            return BoardServiceOutcome(
                action="start",
                label="启动板端服务",
                status="failed",
                message="模拟模式: SSH 未连通, 无法启动板端服务",
                updated_at=now,
                ego=ego,
            )
        if any(self._mock_sessions.values()):
            return BoardServiceOutcome(
                action="start",
                label="启动板端服务",
                status="failed",
                message="模拟模式: 已有板端 screen 会话在运行, 拒绝重复启动",
                updated_at=now,
                sessions=dict(self._mock_sessions),
                ego=ego,
            )
        self._mock_sessions = {s: True for s in self.config.robot.sessions}
        self._connected = True
        self.board_sessions = BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=dict(self._mock_sessions),
            state="running",
            checked_at=now,
            message="模拟模式: 4 个板端 screen 会话已启动 (未连接实机)",
        )
        self.status = RecordingStatusFact(
            state="idle",
            received_mono=time.monotonic(),
            probe_available=True,
        )
        self.on_status(self.status)
        return BoardServiceOutcome(
            action="start",
            label="启动板端服务",
            status="succeeded",
            message=f"模拟启动板端服务已受理 ({'带 EGO' if ego else '不含 EGO'}, 未连接实机)",
            updated_at=now,
            sessions=dict(self._mock_sessions),
            ego=ego,
        )

    async def stop_board_services(self, *, before_stop: Callable[[BoardSessionFact], None]) -> BoardServiceOutcome:
        fresh = await self.check_board_services()
        now = fresh.checked_at
        if fresh.ssh_ok is not True:
            return BoardServiceOutcome(
                action="stop",
                label="停止板端服务",
                status="failed",
                message="模拟模式: SSH 未连通, 无法停止板端服务",
                updated_at=now,
            )
        before_stop(fresh)
        self._mock_sessions = {s: False for s in self.config.robot.sessions}
        self._connected = False
        self.board_sessions = BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=dict(self._mock_sessions),
            state="stopped",
            checked_at=now,
            message="模拟模式: 板端服务已停止",
        )
        self.status = RecordingStatusFact(
            state="unknown",
            received_mono=None,
            probe_available=False,
            probe_error="板端服务已停止",
        )
        self.on_status(self.status)
        return BoardServiceOutcome(
            action="stop",
            label="停止板端服务",
            status="succeeded",
            message="模拟停止板端服务已完成 (4 个 screen 会话已退出, 未连接实机)",
            updated_at=now,
            sessions=dict(self._mock_sessions),
        )

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        await asyncio.sleep(self._delay(0.3))
        if ((self.status.session_id, self.status.request_id) != (session_id, request_id)
                or self.status.state not in ("starting", "recording")):
            return False, "板端录制会话已变化, 请刷新状态"
        await self.simulate_stop_recording()
        return True, "已模拟接管并停止录制"
