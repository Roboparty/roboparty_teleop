"""Hardware-free B4 RobotLink mock adapter for --mock mode and automated tests."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable
import uuid

from ..config import AppConfig
from .board_services import BoardServiceOutcome, BoardSessionFact, summarize_board_sessions, validate_password
from .control import (
    ACCEPTED_NOTE,
    ACCEPTED_SERVICES,
    CONTROL_BY_ID,
    RobotControlOutcome,
    RobotControlStep,
    SERVICE_LABELS,
    SUCCESS_MESSAGES,
)
from .probe import RecordingStatusFact
from .service import BaseRobotLinkService, DiskUsage
from .ssh import utc_now


logger = logging.getLogger(__name__)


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
        self._recording_task = "teleop"
        self._next_missing_topics: list[str] = []
        self._connected = True
        self._mock_sessions: dict[str, bool] = {s: True for s in config.robot.sessions}
        self._mock_ssh_ok = True
        session_count = len(self._mock_sessions)
        self.board_sessions = BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=dict(self._mock_sessions),
            state="running",
            checked_at=utc_now(),
            message=f"模拟模式: {session_count} 个板端 screen 会话运行中 (未连接实机)",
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

    async def simulate_start_recording(self, request_id: str, *, task: str = "teleop") -> str:
        self._recording_task = task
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
        error = "保存时发生写入异常 (模拟)" if result == "incomplete" else ""
        if session_id and result in ("saved", "incomplete"):
            from ..library.mock_data import write_capture

            try:
                await asyncio.to_thread(
                    write_capture, self.config, session_id=session_id, request_id=request_id,
                    task=self._recording_task, duration_s=elapsed, result=result, missing_topics=missing,
                )
            except OSError as exc:
                logger.exception("模拟录制文件保存失败")
                result, error = "incomplete", f"模拟录制文件保存失败: {exc}"
        self.status = RecordingStatusFact(
            state="idle",
            result=result,
            error=error,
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
            updated_at=utc_now(),
            steps=steps,
        )

    async def check_board_services(self) -> BoardSessionFact:
        await asyncio.sleep(self._delay(0.15))
        checked_at = utc_now()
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
        state, msg = summarize_board_sessions(self._mock_sessions, prefix="模拟模式: ")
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
        now = utc_now()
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
            message=f"模拟模式: {len(self._mock_sessions)} 个板端 screen 会话已启动 (未连接实机)",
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
            message=f"模拟停止板端服务已完成 ({len(self._mock_sessions)} 个 screen 会话已退出, 未连接实机)",
            updated_at=now,
            sessions=dict(self._mock_sessions),
        )

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        await asyncio.sleep(self._delay(0.3))
        if (
            (self.status.session_id, self.status.request_id) != (session_id, request_id)
            or self.status.state not in ("starting", "recording")
        ):
            return False, "板端录制会话已变化, 请刷新状态"
        await self.simulate_stop_recording()
        return True, "已模拟接管并停止录制"
