"""Account & task platform adapter layer (tasks.md §3)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import (
    PlatformAuthError,
    PlatformError,
    PlatformProtocolError,
    PlatformRejected,
    PlatformUnavailable,
    TaskPlatform,
)
from .dto import AssignmentPage, PlatformAccount, PlatformTask, ReportAck, TaskCheckpoint
from .http import HttpTaskPlatform
from .local import LocalAdminTaskPlatform
from .mock import MockTaskPlatform, demo_fixture

if TYPE_CHECKING:
    from ..config import AppConfig

__all__ = [
    "AssignmentPage",
    "HttpTaskPlatform",
    "MockTaskPlatform",
    "LocalAdminTaskPlatform",
    "PlatformAccount",
    "PlatformAuthError",
    "PlatformError",
    "PlatformProtocolError",
    "PlatformRejected",
    "PlatformTask",
    "PlatformUnavailable",
    "ReportAck",
    "TaskCheckpoint",
    "TaskPlatform",
    "build_platform",
    "demo_fixture",
]


def build_platform(config: AppConfig) -> TaskPlatform:
    """Use the local admin ledger by default, independently of the hardware mode."""
    if config.task_source == "disabled":
        return DisabledTaskPlatform(config.station_id)
    if config.task_source == "local":
        return LocalAdminTaskPlatform(config.data_dir / "platform" / "local_admin.json")
    if config.task_source == "platform":
        return HttpTaskPlatform(config.platform_url, timeout_s=config.platform_timeout_s)
    if config.task_source != "mock":
        raise ValueError(f"未知的任务来源 RP_TASK_SOURCE={config.task_source!r} (可选 local / disabled / mock / platform)")
    return MockTaskPlatform(
        config.platform_fixture_path,
        offline=config.platform_mock_offline,
        account_id=config.account_id_override,
        account_name=config.account_name_override,
    )


class DisabledTaskPlatform:
    """No external task service has been configured. Local recording remains available."""
    kind = "disabled"

    def __init__(self, station_id: str) -> None:
        self.station_id = station_id

    async def get_me(self) -> PlatformAccount:
        return PlatformAccount(account_id=f"local:{self.station_id}", display_name="本地采集")

    async def list_assignments(self, cursor, pending_reports) -> AssignmentPage:
        raise PlatformUnavailable("未配置任务平台")

    async def report_batch(self, report, report_ids) -> ReportAck:
        raise PlatformUnavailable("未配置任务平台")
