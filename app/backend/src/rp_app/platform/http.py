"""HTTP task platform client (tasks.md §3.3). Reserved until the platform exists."""

from __future__ import annotations

from typing import Any

from .dto import AssignmentPage, PlatformAccount, ReportAck


class HttpTaskPlatform:
    """Placeholder: constructing it fails loudly so `RP_TASK_SOURCE=platform` cannot silently degrade."""

    kind = "platform"

    def __init__(self, base_url: str, *, timeout_s: float = 10.0) -> None:
        raise NotImplementedError(
            "任务平台尚未接入: RP_TASK_SOURCE=platform 暂不可用, 可使用 disabled 本地采集，或显式选择 mock 进行演示."
        )

    async def get_me(self) -> PlatformAccount:  # pragma: no cover - unreachable
        raise NotImplementedError

    async def list_assignments(self, cursor: str | None, pending_reports: dict[str, list[str]]) -> AssignmentPage:  # pragma: no cover
        raise NotImplementedError

    async def report_batch(self, report: dict[str, Any], report_ids: list[str]) -> ReportAck:  # pragma: no cover
        raise NotImplementedError
