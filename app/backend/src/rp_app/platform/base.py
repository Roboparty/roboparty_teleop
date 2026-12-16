"""Task platform adapter protocol and the four error classes B11 handles (tasks.md §3.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .dto import AssignmentPage, PlatformAccount, ReportAck


class PlatformError(Exception):
    """Base class: every adapter failure is mapped onto exactly one subclass."""


class PlatformUnavailable(PlatformError):
    """Network unreachable, timeout, or 5xx. Sync → offline; report → failed with backoff."""


class PlatformAuthError(PlatformError):
    """Token rejected. Account → expired; sync and reports pause until re-login."""


class PlatformRejected(PlatformError):
    """Business refusal of a report (task cancelled, code mismatch). Not retried automatically."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PlatformProtocolError(PlatformError):
    """Response does not match the contract. Sync → error; report → failed with backoff."""


class TaskPlatform(Protocol):
    """Upstream account & task platform client. `pending_reports` / `report_ids` use platform task IDs."""

    kind: str

    async def get_me(self) -> PlatformAccount: ...

    async def list_assignments(
        self, cursor: str | None, pending_reports: dict[str, list[str]]
    ) -> AssignmentPage: ...

    async def report_batch(self, report: dict[str, Any], report_ids: list[str]) -> ReportAck: ...
