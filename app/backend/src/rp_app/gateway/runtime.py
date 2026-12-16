"""B1 runtime assembly: wires B2–B6 and B10 into one process and owns their start/stop order."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import logging
from typing import Any

from ..config import AppConfig
from ..hub.state_hub import StateHub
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
        self.hub = StateHub(lambda rev, operator: self.workflow.build_snapshot(rev, operator))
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
        self.workflow.shutdown_timers()
        # Unwinds in reverse: every step runs even if an earlier one raises.
        async with AsyncExitStack() as teardown:
            teardown.callback(self.store.close)
            teardown.push_async_callback(self.hub.stop)
            teardown.push_async_callback(self.robot.stop)
            teardown.push_async_callback(self.teleop.shutdown)
            teardown.push_async_callback(self.standby_preview.stop)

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
