"""Top-level application snapshot composed from the capture, checklist, and status views."""

from __future__ import annotations

from pydantic import BaseModel, Field

from .common import DeviceId, PageMode, RobotMode
from .data import DataSummaryView
from .checklist import BoardServiceView, ChecklistItemView
from .capture import (
    BatchView,
    BeatsView,
    CalibrationView,
    DiskAlertBannerView,
    MoreMenuView,
    PrecheckView,
    ReviewView,
    SegmentActiveView,
    WizardView,
)
from .status import ActivityLogEntryView, PreviewView, StatusbarView, TelemetryChannelView
from .tasks import TasksSummaryView


class OperatorView(BaseModel):
    holder_id: str | None = None
    connected_clients: int = 0
    # Login session behind the lease holder: tells "another tab" apart from "another account" (auth.md §6).
    holder_account: str | None = None
    holder_session_id: str | None = None


class CaptureStateView(BaseModel):
    mode: PageMode
    checks: list[ChecklistItemView]
    pass_count: int
    focus_preview: bool = False
    device: DeviceId | None = None
    robot_mode: RobotMode | None = None
    batch: BatchView | None = None
    precheck: PrecheckView | None = None
    batch_applying: str | None = None
    disk_alert: DiskAlertBannerView | None = None
    beats: BeatsView
    seg: SegmentActiveView | None = None
    marked_tags: list[str] = Field(default_factory=list)
    rec_unknown: bool = False
    result_unknown: bool = False
    review: ReviewView | None = None
    statusbar: StatusbarView
    telemetry: list[TelemetryChannelView]
    preview: PreviewView
    log: list[ActivityLogEntryView]
    more: MoreMenuView
    board_services: BoardServiceView | None = None
    restore_note: str
    mark_enabled: bool
    mark_tags: list[str]
    calib: CalibrationView | None = None
    wizard: WizardView | None = None
    wearers: list[str]
    last_wearer: str
    shortcuts_enabled: bool = True


class AppSnapshot(BaseModel):
    rev: int
    server_time_ms: int
    mock_mode: bool
    operator: OperatorView
    capture: CaptureStateView
    tasks: TasksSummaryView
    data: DataSummaryView | None = None
