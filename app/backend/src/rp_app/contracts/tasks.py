"""B11 task & identity view models (backend/docs/tasks.md §7.3). The frontend renders them verbatim."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def _all_required(schema: dict, _cls: type) -> None:
    # The backend always serializes every field (defaults included); say so in the exported
    # schema so the generated TypeScript types do not mark them optional.
    if "properties" in schema:
        schema["required"] = list(schema["properties"])


class _View(BaseModel):
    model_config = ConfigDict(json_schema_extra=_all_required)

AccountState = Literal["signed_in", "signed_out", "expired"]
SyncState = Literal["ok", "syncing", "offline", "error", "stale", "signed_out", "expired"]
SyncTone = Literal["ok", "warn", "err", "muted"]
TaskStatusId = Literal["not_started", "in_progress", "paused", "completed", "cancelled"]
TaskFlagTone = Literal["brand", "neutral", "ok", "warn", "warn-soft", "priority"]
TaskTab = Literal["todo", "done", "none"]
ReportState = Literal["current", "draft", "pending", "sending", "failed", "acked", "rejected", "local", "none"]
ReportTone = Literal["neutral", "ok", "warn", "err"]


class AccountInfoView(_View):
    account_id: str
    display_name: str
    role: str = "operator"


class AccountView(_View):
    state: AccountState
    account: AccountInfoView | None = None
    station_id: str
    mock: bool = False


class SyncView(_View):
    state: SyncState
    text: str
    tone: SyncTone
    title: str
    last_success_at: str | None = None


class TaskCountsView(_View):
    """Summary-bar status filters (tasks.md §5.1). Each count equals the number of cards the filter
    shows: cards carrying the `due_soon` / `overdue` / `report` flag. `pending_reports` is the number
    of unresolved report batches behind `report_tasks`, used in the filter's title only."""

    todo: int = 0
    due_soon: int = 0
    overdue: int = 0
    report_tasks: int = 0
    pending_reports: int = 0
    report_issue: bool = False


class TasksSummaryView(_View):
    account: AccountView
    sync: SyncView
    counts: TaskCountsView
    current_task_id: str | None = None
    home: Literal["capture", "tasks"] = "tasks"
    rev: int = 0


class TaskStatusView(_View):
    id: TaskStatusId
    label: str


class TaskFlagView(_View):
    id: str
    label: str
    tone: TaskFlagTone


class TaskDueView(_View):
    date: str
    short: str
    long: str
    overdue: bool = False
    overdue_days: int = 0
    soon: bool = False


class TaskProgressView(_View):
    platform: int
    pending: int
    rejected: int
    current: int
    settled: int
    done: int
    remaining: int


class TaskCardView(_View):
    id: str
    source: Literal["local", "platform"]
    code: str
    title: str
    target: int
    assigned_by: str = ""
    progress: TaskProgressView
    status: TaskStatusView
    due: TaskDueView | None = None
    flags: list[TaskFlagView] = Field(default_factory=list)
    tab: TaskTab
    current: bool = False
    search_text: str


class TaskOrderView(_View):
    """Card ids per tab in display order (tasks.md §2.3 sort keys, applied by the backend)."""

    todo: list[str] = Field(default_factory=list)
    done: list[str] = Field(default_factory=list)
    all: list[str] = Field(default_factory=list)


class TaskTabCountsView(_View):
    todo: int = 0
    done: int = 0
    all: int = 0


class TaskListView(_View):
    items: list[TaskCardView]
    order: TaskOrderView
    counts: TaskTabCountsView
    sync: SyncView
    account: AccountView
    rev: int


class TaskPriorityView(_View):
    id: Literal["high", "normal", "low"]
    label: str


class TaskRequirementView(_View):
    key: Literal["code", "device", "hands", "max_sec", "scene", "due", "priority", "assigned_by", "assigned_at"]
    label: str
    value: str
    value_id: str | None = None
    tone: Literal["warn"] | None = None
    extra: str | None = None


class TaskReferenceView(_View):
    kind: str
    name: str
    url: str
    host: str


class TaskReportView(_View):
    state: ReportState
    label: str
    tone: ReportTone = "neutral"
    title: str | None = None
    report_id: str | None = None


class TaskBatchRowView(_View):
    batch_id: str
    name: str
    current: bool = False
    live: bool = False
    started_at: str
    wearer: str = ""
    valid: int = 0
    report: TaskReportView
    retry_enabled: bool = False
    data_href: str | None = None


class TaskSecondaryActionView(_View):
    label: str
    action: Literal["goto_capture"] = "goto_capture"


class TaskPrimaryView(_View):
    label: str
    action: Literal["select", "goto_capture"] | None = None
    enabled: bool = False
    reason: str | None = None
    secondary: TaskSecondaryActionView | None = None


class TaskProgressLabelsView(_View):
    platform: str
    pending: str


class TaskDetailView(TaskCardView):
    assigned_at: str = ""
    priority: TaskPriorityView
    requirements: list[TaskRequirementView] = Field(default_factory=list)
    instruction: str = ""
    references: list[TaskReferenceView] = Field(default_factory=list)
    references_offline: bool = False
    note: str = ""
    batches: list[TaskBatchRowView] = Field(default_factory=list)
    primary: TaskPrimaryView
    stale: bool = False
    progress_labels: TaskProgressLabelsView
    progress_help: str = ""


class TaskSyncResultView(_View):
    state: SyncState
    rev: int


class TaskReportRetryView(_View):
    report_id: str
    state: ReportState
    rev: int
