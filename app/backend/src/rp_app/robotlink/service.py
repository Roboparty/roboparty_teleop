"""B4 RobotLinkService: ROS 2 Humble probe manager, SSH disk/session queries, and robot Trigger controls."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid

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


class RobotLinkService(BaseRobotLinkService):
    """Real B4 implementation: ROS 2 Humble probe subprocess + SSH df/screen + whitelisted controls."""

    def __init__(
        self,
        config: AppConfig,
        on_status: Callable[[RecordingStatusFact], None],
        *,
        trigger_client: RobotTriggerClient | None = None,
        board_service_manager: BoardServiceManager | None = None,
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
        self.takeover_supported = config.takeover_stop_enabled

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._spawn_probe()
        if self._watch_task is None or self._watch_task.done():
            self._watch_task = asyncio.create_task(self._freshness_loop(), name="rp-ros-probe-freshness")

    async def stop(self) -> None:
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

    def _spawn_probe(self) -> None:
        worker = Path(__file__).with_name("probe_worker.py").resolve()
        ros_env_sh = (self.config.teleop_dir / "scripts" / "ros_environment.sh").resolve()
        if not Path(self.config.ros_setup_local).is_file():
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
        if "FASTRTPS_DEFAULT_PROFILES_FILE" not in env:
            default_dds = self.config.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
            if default_dds.is_file():
                env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(default_dds)

        try:
            self._proc = subprocess.Popen(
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

        threading.Thread(target=self._reader_thread, args=(self._proc,), name="rp-ros-probe-reader", daemon=True).start()

    def _reader_thread(self, proc: subprocess.Popen[bytes]) -> None:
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
                    self._loop.call_soon_threadsafe(self._handle_probe_message, msg)
        except RuntimeError:
            pass
        finally:
            stderr_text = ""
            try:
                if proc.stderr:
                    stderr_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
            except OSError:
                pass
            if self._loop is not None:
                try:
                    self._loop.call_soon_threadsafe(self._on_probe_exit, stderr_text)
                except RuntimeError:
                    pass

    def _handle_probe_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "ready":
            self.status.probe_available = True
            self.status.probe_error = ""
            self.on_status(self.current_status())
            return
        if kind == "unavailable":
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

    def _on_probe_exit(self, stderr_text: str) -> None:
        if self._proc is None:
            return
        self.status.probe_available = False
        if not self.status.probe_error:
            self.status.probe_error = stderr_text.splitlines()[-1] if stderr_text else "ROS 探针已退出"
        self.on_status(self.current_status())

    async def _freshness_loop(self) -> None:
        was_fresh = False
        while True:
            await asyncio.sleep(0.5)
            fresh = self.status.received_mono is not None and (time.monotonic() - self.status.received_mono) <= self.config.status_timeout_s
            if was_fresh and not fresh:
                self.on_status(self.current_status())
            was_fresh = fresh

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

    async def check_board_services(self) -> BoardSessionFact:
        fact = await self.board_service_manager.check_sessions()
        self.board_sessions = fact
        return fact

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        outcome, fact = await self.board_service_manager.start_services(ego=ego, password=password)
        self.board_sessions = fact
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
