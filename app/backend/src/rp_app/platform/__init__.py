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
from .mock import MockTaskPlatform, demo_fixture

if TYPE_CHECKING:
    from ..config import AppConfig

__all__ = [
    "AssignmentPage",
    "HttpTaskPlatform",
    "MockTaskPlatform",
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
    """Select the adapter by `RP_TASK_SOURCE` (`mock` default; `platform` once the platform exists)."""
    if config.task_source == "platform":
        return HttpTaskPlatform(config.platform_url, timeout_s=config.platform_timeout_s)
    if config.task_source != "mock":
        raise ValueError(f"未知的任务来源 RP_TASK_SOURCE={config.task_source!r} (可选 mock / platform)")
    return MockTaskPlatform(
        config.platform_fixture_path,
        offline=config.platform_mock_offline,
        account_id=config.account_id_override,
        account_name=config.account_name_override,
    )
