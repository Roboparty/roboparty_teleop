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
from ..hub.state_hub import StateHub
from ..readiness import ReadinessService
from ..robotlink import BaseRobotLinkService, MockRobotLinkService, RecordingStatusFact, RobotLinkService
from ..store.database import AppStore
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
        self.store = AppStore(config.data_dir / "app.db", seed_demo_tasks=config.mock_mode)
        self.readiness = ReadinessService(self.store, ack_ttl_s=config.ack_ttl_s)
        self.auth = AuthService(
            self.store,
            BuiltinAccountProvider(config.admin_password),
            ttl_s=config.auth_session_ttl_s,
            grace_s=config.auth_seat_grace_s,
        )
        self.hub = StateHub(
            lambda rev, operator: self.workflow.build_snapshot(rev, operator),
            is_eligible=self.auth.is_client_eligible,
            describe_client=self.auth.client_owner,
        )
        self.auth.bind_live_channel(self.hub)
        self.admin_token = config.admin_token or secrets.token_urlsafe(32)
        self.admin_token_path = config.data_dir / "admin.token"
        self._admin_token_written = False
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
            on_change=self.hub.mark_dirty,
            get_rev=lambda: self.hub.rev,
        )
        self.commands = CommandExecutor(self.workflow, self.hub)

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

    # -- Lifecycle --------------------------------------------------------------

    async def start(self) -> None:
        self.auth.start()
        self._write_admin_token()
        self.hub.start()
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
        self.hub.publish_state_change("capture")
        self._standby_preview_task = asyncio.create_task(self.standby_preview.start(), name="rp-standby-preview")
        self._pico_monitor = asyncio.create_task(self._monitor_pico_service(), name="rp-pico-service-monitor")

    async def stop(self) -> None:
        await _cancel_background(self._pico_monitor, "PICO PC Service 监控")
        self._pico_monitor = None
        await _cancel_background(self._standby_preview_task, "待机 3D 预览")
        self._standby_preview_task = None
        await self.commands.drain()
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
