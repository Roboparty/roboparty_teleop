"""B1 runtime assembly: wires B2–B6 and B10 into one process and owns their start/stop order."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import logging
import os
import secrets
from typing import Any

from ..auth import AuthService, BuiltinAccountProvider
from ..config import AppConfig
from ..contracts import AppSnapshot, OperatorView
from ..hub.state_hub import StateHub
from ..library.module import DataModule
from ..library.service import LiveRecording
from ..readiness import ReadinessService
from ..robotlink import BaseRobotLinkService, MockRobotLinkService, RecordingStatusFact, RobotLinkService
from ..platform import build_platform
from ..store.database import AppStore
from ..tasks import TaskService
from ..teleop import (
    BasePicoPcServiceManager,
    BaseStandbyPreviewService,
    BaseTeleopService,
    MockPicoPcServiceManager,
    MockStandbyPreviewService,
    MockTeleopService,
    PicoPcServiceManager,
    StandbyPreviewService,
    TeleopService,
)
from ..workflow import CaptureWorkflowEngine
from .commands import CommandExecutor

PICO_SERVICE_POLL_S = 5.0
logger = logging.getLogger(__name__)


class AppRuntime:
    """Single-process runtime: adapter selection (real vs mock), lifecycle, and background monitors."""

    def __init__(self, config: AppConfig, *, fast_mock: bool = False) -> None:
        self.config = config
        # New databases get no local task seed: tasks come from the (mock) platform (tasks.md §9.3).
        self.store = AppStore(config.data_dir / "app.db")
        self.readiness = ReadinessService(self.store, ack_ttl_s=config.ack_ttl_s)
        self.auth = AuthService(
            self.store,
            BuiltinAccountProvider(config.admin_password),
            ttl_s=config.auth_session_ttl_s,
            grace_s=config.auth_seat_grace_s,
        )
        self.hub = StateHub(
            self._build_snapshot,
            is_eligible=self.auth.is_client_eligible,
            describe_client=self.auth.client_owner,
        )
        self.auth.bind_live_channel(self.hub)
        self.admin_token = config.admin_token or secrets.token_urlsafe(32)
        self.admin_token_path = config.data_dir / "admin.token"
        self._admin_token_written = False
        self.platform = build_platform(config)
        self.tasks = TaskService(config, self.store, self.platform, on_change=self.hub.mark_dirty)
        self._pico_monitor: asyncio.Task[None] | None = None
        self._standby_preview_task: asyncio.Task[None] | None = None

        if config.mock_mode:
            self.teleop: BaseTeleopService = MockTeleopService(self._on_teleop_event, fast=fast_mock)
            self.robot: BaseRobotLinkService = MockRobotLinkService(config, self._on_robot_status, fast=fast_mock)
            self.pico_service: BasePicoPcServiceManager = MockPicoPcServiceManager(config.pico_service_dir)
            self.standby_preview: BaseStandbyPreviewService = MockStandbyPreviewService(self.hub.mark_dirty)
        else:
            self.teleop = TeleopService(config, self._on_teleop_event)
            self.robot = RobotLinkService(config, self._on_robot_status)
            self.pico_service = PicoPcServiceManager(
                config.pico_service_dir,
                config.data_dir / "logs",
                robot_host=config.robot.host,
                preferred_ip=config.pico_pc_server_ip,
            )
            self.standby_preview = StandbyPreviewService(config, on_change=self.hub.mark_dirty)

        self.workflow = CaptureWorkflowEngine(
            config=config,
            store=self.store,
            readiness=self.readiness,
            teleop=self.teleop,
            robot=self.robot,
            pico_service=self.pico_service,
            standby_preview=self.standby_preview,
            tasks=self.tasks,
            on_change=self.hub.mark_dirty,
            get_rev=lambda: self.hub.rev,
        )
        self.commands = CommandExecutor(self.workflow, self.hub)
        self.data = DataModule(
            config,
            self.store,
            live=self._live_recording,
            board_free_gb=lambda: self.robot.last_disk.board_gb,
            publish=self._publish_data,
            fast=fast_mock,
        )
        self.workflow.data_todo = self.data.library.todo_total
        self._last_rec_state: tuple[str, str] = ("", "")

    def _build_snapshot(self, rev: int, operator: OperatorView) -> AppSnapshot:
        snap = self.workflow.build_snapshot(rev, operator)
        data = getattr(self, "data", None)
        return snap.model_copy(update={"data": data.library.summary()}) if data is not None else snap

    def _live_recording(self) -> LiveRecording:
        fact = self.robot.current_status()
        probe_ok = fact.probe_available and fact.state not in ("unknown", "")
        return LiveRecording(
            state=fact.state or "unknown",
            session_id=fact.session_id,
            probe_ok=probe_ok,
            was_recording=self.workflow.state.recording.was_recording,
        )

    def _publish_data(self) -> None:
        # Data changes also move the status-bar todo total and batch redo counts on the capture page.
        self.hub.publish_state_change("data")
        self.hub.mark_dirty()

    def active_preview_url(self) -> str | None:
        if self.teleop.status == "running" and self.teleop.facts.preview_url:
            return self.teleop.facts.preview_url
        return self.standby_preview.preview_url

    # -- Adapter callbacks (B3/B4 → B6) -----------------------------------------

    def _on_teleop_event(self, kind: str, data: dict[str, Any]) -> None:
        self.workflow.on_teleop_event(kind, data)
        if kind == "teleop_control":
            self.hub.publish_event("control_event", data)

    def _on_robot_status(self, fact: RecordingStatusFact) -> None:
        self.workflow.on_robot_status(fact)
        key = (fact.state, fact.session_id)
        if key != self._last_rec_state:
            # Recording started/finished: refresh the robot listing and re-evaluate the recording gate.
            self._last_rec_state = key
            self.data.on_recording_change()

    # -- Lifecycle --------------------------------------------------------------

    async def start(self) -> None:
        self.auth.start()
        self._write_admin_token()
        self.hub.start()
        await self.tasks.start()
        await self.robot.start()
        await self.robot.refresh_disk()
        for label, probe in (
            ("板端服务启动检查", self.robot.check_board_services),
            ("PICO PC Service 启动检查", self.pico_service.check),
        ):
            try:
                await probe()
            except Exception:
                logger.warning("%s失败, 等待操作端重新检查", label, exc_info=True)
        await self.data.start()
        self.hub.publish_state_change("capture")
        self._standby_preview_task = asyncio.create_task(self.standby_preview.start(), name="rp-standby-preview")
        self._pico_monitor = asyncio.create_task(self._monitor_pico_service(), name="rp-pico-service-monitor")

    async def stop(self) -> None:
        await _cancel_background(self._pico_monitor, "PICO PC Service 监控")
        self._pico_monitor = None
        await _cancel_background(self._standby_preview_task, "待机 3D 预览")
        self._standby_preview_task = None
        await self.commands.drain()
        await self.tasks.stop()
        await self.data.stop()
        self.workflow.shutdown_timers()
        self.auth.stop()
        self._remove_admin_token()
        # Unwinds in reverse: every step runs even if an earlier one raises.
        async with AsyncExitStack() as teardown:
            teardown.callback(self.store.close)
            teardown.push_async_callback(self.hub.stop)
            teardown.push_async_callback(self.robot.stop)
            teardown.push_async_callback(self.teleop.shutdown)
            teardown.push_async_callback(self.standby_preview.stop)

    # -- Local admin token (auth.md §5.2) ---------------------------------------

    def _write_admin_token(self) -> None:
        """Write the admin token for the `rp-app auth` CLI; owner-only (0600), removed again on stop."""
        path = self.admin_token_path
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, self.admin_token.encode("utf-8"))
        finally:
            os.close(fd)
        self._admin_token_written = True

    def _remove_admin_token(self) -> None:
        if not self._admin_token_written:
            return
        self._admin_token_written = False
        try:
            if self.admin_token_path.read_text(encoding="utf-8") == self.admin_token:
                self.admin_token_path.unlink()
        except OSError:
            pass

    async def _monitor_pico_service(self) -> None:
        while True:
            await asyncio.sleep(PICO_SERVICE_POLL_S)
            if self.teleop.device != "pico" or self.pico_service.current_fact().state != "running":
                continue
            try:
                await self.pico_service.check()
            except OSError:
                continue
            self.hub.mark_dirty()


async def _cancel_background(task: asyncio.Task[None] | None, label: str) -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:
        logger.exception("%s后台任务异常退出", label)
