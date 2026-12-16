"""Data module view models (backend/docs/data.md §2.4): list rows, detail drawer, QC workspace, jobs, cleanup.

The frontend renders these as-is; stages, labels, tones, action availability and disabled reasons are
all decided here. Timestamps named ``*_at`` are epoch milliseconds; ``*_text`` / ``time`` fields are
preformatted Beijing time (recordings are named and displayed in Asia/Shanghai).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import ErrorDetail


class _Model(BaseModel):
    """Responses always serialize every field, so the exported schema marks defaulted fields required."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


DataTone = Literal["neutral", "primary", "ok", "warn", "err"]
CellState = Literal["pending", "active", "done", "error"]
RobotState = Literal["saved", "incomplete", "unfinalized", "recording", "saving", "unreadable", "offline", "none"]
LocalState = Literal["none", "partial", "present"]
SegmentStatus = Literal["pending_accept", "accepted", "deferred", "redo", "none"]
Stage = Literal[
    "in_progress", "corrupted", "abnormal", "transferring", "pending_transfer",
    "pending_qc", "pending_archive", "archived", "gone",
]
QcConclusion = Literal["passed", "conditional", "rejected"]
JobKind = Literal["transfer", "replay_build", "smooth", "cleanup"]
JobState = Literal["queued", "waiting", "running", "succeeded", "failed", "interrupted", "cancelled"]
CleanupScope = Literal["robot", "cache", "local", "processed"]
ReplayState = Literal[
    "building", "ready", "opening", "env_missing", "exited", "failed", "no_raw", "legacy", "permission_required",
]


class DataErrorDetail(ErrorDetail):
    """ErrorDetail plus per-field validation messages and skipped targets for batch commands."""

    fields: dict[str, str] | None = None
    skipped: list[NoticeItemView] | None = None


# -- list ---------------------------------------------------------------------------


class PillView(_Model):
    text: str
    tone: DataTone


class ProgressCellView(_Model):
    state: CellState
    label: str
    tone: DataTone | None = None
    progress: float | None = None


class LocationView(_Model):
    main: str
    sub: str = ""
    tone: DataTone


class DataActionView(_Model):
    id: str
    label: str
    primary: bool = False
    enabled: bool = True
    disabled_reason: str | None = None
    diagnostic_target: str | None = None
    placeholder: bool = False


class RowJobView(_Model):
    job_id: str
    kind: JobKind
    state: JobState
    stage_text: str
    progress: float | None = None
    cancellable: bool = True


class DerivedRowView(_Model):
    derived_id: str
    source_session_id: str
    label: str
    bytes: int | None = None
    created_at: int | None = None
    sigma_ms: float | None = None
    gap_ms: float | None = None
    actions: list[DataActionView] = Field(default_factory=list)
    pending: bool = False
    stage_text: str | None = None
    progress: float | None = None
    job_id: str | None = None


class RecordingSummaryView(_Model):
    session_id: str
    started_at: int
    duration_s: float | None = None
    total_bytes: int | None = None
    task_name: str | None = None
    batch_id: str | None = None
    batch_name: str | None = None
    trial: bool = False
    has_sheet: bool = False
    wearer: str | None = None
    device: str | None = None
    ego_enabled: bool | None = None
    mark_count: int = 0
    robot_state: RobotState
    last_known_robot_state: str
    schema_version: int | None = None
    legacy_schema: bool = False
    segment_status: SegmentStatus
    local_state: LocalState
    local_verified: bool = False
    location: LocationView
    replay_state: Literal["complete", "stale", "building", "none"]
    capture_outcome: str
    qc_conclusion: QcConclusion | None = None
    qc_text: str
    qc_tone: DataTone
    archived: bool = False
    stage: Stage
    stage_pill: PillView
    progress_cells: list[ProgressCellView]
    flags: list[str] = Field(default_factory=list)
    next_action: DataActionView | None = None
    actions: list[DataActionView] = Field(default_factory=list)
    active_job: RowJobView | None = None
    derived: list[DerivedRowView] = Field(default_factory=list)
    selectable_for_batch: bool = True
    select_disabled_reason: str | None = None


class TodoCountsView(_Model):
    transfer: int = 0
    qc: int = 0
    deferred: int = 0
    cleanup: int = 0
    total: int = 0


class TabCountsView(_Model):
    pending: int = 0
    all: int = 0
    abnormal: int = 0


class StorageSideView(_Model):
    online: bool
    free_gb: float | None = None
    free_text: str
    pct: int | None = None
    segments: int | None = None
    low: bool = False


class StorageView(_Model):
    local: StorageSideView
    robot: StorageSideView


class BatchOptionView(_Model):
    id: str
    name: str
    task: str | None = None
    trial: bool = False
    redo: int = 0


class RecordingGateView(_Model):
    active: bool
    state: str


class NoticeItemView(_Model):
    session_id: str
    reason: str
    next_step: str = ""


class NoticeView(_Model):
    id: str
    job_id: str
    kind: JobKind
    succeeded: int
    cancelled: int = 0
    failed: list[NoticeItemView] = Field(default_factory=list)
    skipped: list[NoticeItemView] = Field(default_factory=list)


class RecordingListView(_Model):
    rows: list[RecordingSummaryView]
    counts: TodoCountsView
    tab_counts: TabCountsView
    storage: StorageView
    batches: list[BatchOptionView]
    robot_online: bool
    robot_error: str | None = None
    recording_gate: RecordingGateView
    mock_mode: bool = False
    notices: list[NoticeView] = Field(default_factory=list)
    last_operator: str = ""
    library_rev: int = 0


# -- detail -------------------------------------------------------------------------


class TimelineEntryView(_Model):
    time: str
    text: str


class TimelineStageView(_Model):
    key: Literal["capture", "transfer", "qc", "post", "archive"]
    title: str
    state: Literal["done", "current", "error", "pending"]
    time: str = ""
    person: str = ""
    summary: str
    optional: bool = False
    history: list[TimelineEntryView] = Field(default_factory=list)


class ForensicView(_Model):
    kind: Literal["incomplete", "unfinalized", "corrupted"]
    title: str
    error: str | None = None
    missing: list[str] = Field(default_factory=list)
    queue_dropped: int | None = None
    note: str
    steps: list[str]


class EgoInfoView(_Model):
    serial: str | None = None
    name: str | None = None
    firmware: str | None = None
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    fps: float | None = None
    imu_rate: float | None = None


class TopicCountView(_Model):
    topic: str
    count: int
    missing: bool = False
    ego: bool = False


class MachineMetaView(_Model):
    schema_version: int | None = None
    started_at: str
    closed_at: str
    start_time_ns: str
    closed_time_ns: str | None = None
    duration_s: float | None = None
    total_bytes: int | None = None
    ego_enabled: bool = False
    ego: EgoInfoView | None = None
    queue_dropped: int = 0
    counts_final: bool
    status: str
    error: str | None = None
    missing_topics: list[str] = Field(default_factory=list)
    expected: int
    topic_counts: list[TopicCountView]
    timezone: str = ""
    timestamp_source: str = ""


class TransferFileView(_Model):
    path: str
    bytes: int
    sha256: str


class TransferInfoView(_Model):
    status: str
    status_text: str
    source_host: str
    remote_root: str
    completed_at: str
    file_count: int
    files: list[TransferFileView]


class WarningView(_Model):
    key: str
    en: str
    zh: str
    acked: bool = False


class TopicBriefView(_Model):
    topic: str
    hz: float | None = None
    max_gap: float | None = None


class ReplaySummaryView(_Model):
    status: Literal["complete", "stale", "building", "none"]
    status_text: str
    built_at: str | None = None
    rrd_bytes: int | None = None
    warnings: list[WarningView] = Field(default_factory=list)
    brief: list[TopicBriefView] = Field(default_factory=list)


class MarkView(_Model):
    tag: str
    note: str = ""
    elapsed_s: float
    at: str


class SheetRevisionView(_Model):
    revision: int
    outcome: str | None = None
    wearer: str
    note: str = ""
    time: str


class SheetDefaultsView(_Model):
    outcome: str
    wearer: str
    note: str


class SheetInfoView(_Model):
    has_sheet: bool
    batch: str | None = None
    task: str | None = None
    trial: bool = False
    wearer: str | None = None
    device: str | None = None
    run_id: str | None = None
    config_hash: str | None = None
    outcome: str
    note: str = ""
    field_redo: bool = False
    marks: list[MarkView] = Field(default_factory=list)
    revisions: list[SheetRevisionView] = Field(default_factory=list)
    mode: Literal["fill", "revise"] | None = None
    blocked_reason: str | None = None
    defaults: SheetDefaultsView
    outcomes: list[str] = Field(default_factory=lambda: ["成功", "失败", "中断"])


class JointMetricView(_Model):
    joint: str
    rms_change_rad: float
    max_change_rad: float
    raw_max_step_rad: float
    smooth_max_step_rad: float
    raw_rms_step_rad: float
    smooth_rms_step_rad: float


class DerivedDetailView(_Model):
    id: str
    sigma_ms: float | None = None
    gap_ms: float | None = None
    bytes: int | None = None
    created_at: str
    joints: list[JointMetricView] = Field(default_factory=list)
    path: str
    actions: list[DataActionView] = Field(default_factory=list)


class PathView(_Model):
    key: str
    label: str
    path: str
    bytes: int | None = None


class RecordingDetailView(RecordingSummaryView):
    started_text: str
    timeline: list[TimelineStageView]
    forensic: ForensicView | None = None
    machine: MachineMetaView | None = None
    machine_missing_reason: str | None = None
    transfer_info: TransferInfoView | None = None
    replay_summary: ReplaySummaryView
    sheet: SheetInfoView
    derived_details: list[DerivedDetailView] = Field(default_factory=list)
    paths: list[PathView] = Field(default_factory=list)


# -- QC workspace -------------------------------------------------------------------


class L1ItemView(_Model):
    key: str
    label: str
    passed: bool | None = None
    detail: str


class L1View(_Model):
    items: list[L1ItemView]
    passed: bool
    warnings: list[WarningView] = Field(default_factory=list)


class L2RowView(_Model):
    topic: str
    label: str
    ego: bool = False
    count: int | None = None
    hz: float | None = None
    max_gap: float | None = None
    stale: int | None = None
    seq: int | None = None
    nonfinite: int = 0


class VideoRowView(_Model):
    topic: str
    label: str
    frames: int
    duration_s: float | None = None


class L2View(_Model):
    rows: list[L2RowView] = Field(default_factory=list)
    videos: list[VideoRowView] = Field(default_factory=list)
    has_ego: bool = False


class L3ItemView(_Model):
    key: str
    label: str
    checked: bool = False


class L4View(_Model):
    outcome: str
    wearer: str | None = None
    note: str = ""
    field_redo: bool = False
    marks: list[MarkView] = Field(default_factory=list)
    failed_hint: str | None = None


class ReplayView(_Model):
    state: ReplayState
    message: str | None = None
    stage_text: str | None = None
    progress: float | None = None
    job_id: str | None = None
    viewer_id: str | None = None
    iframe_url: str | None = None
    rrd_url: str | None = None
    mock: bool = False


class ViewerPreviewView(_Model):
    """Inputs for the static viewer sketch shown in mock mode instead of the Rerun iframe."""

    seed: str
    duration: float
    ego: bool
    marks: list[MarkView] = Field(default_factory=list)
    video_frames: list[VideoRowView] = Field(default_factory=list)


class ConclusionOptionView(_Model):
    id: QcConclusion
    label: str
    tone: DataTone


class QcHistoryView(_Model):
    revision: int
    conclusion: QcConclusion
    text: str
    tone: DataTone
    reason: str = ""
    ranges: list[str] = Field(default_factory=list)
    operator: str
    time: str


class QcWorkspaceView(_Model):
    session_id: str
    task: str | None = None
    batch: str | None = None
    duration_s: float = 0.0
    ego_applicable: bool = False
    replay: ReplayView
    viewer: ViewerPreviewView
    l1: L1View
    l2: L2View
    l3: list[L3ItemView]
    l4: L4View
    conclusions: list[ConclusionOptionView]
    suggested: QcConclusion | None = None
    suggested_text: str | None = None
    history: list[QcHistoryView] = Field(default_factory=list)
    latest: QcConclusion | None = None
    archived: bool = False
    redo_action: DataActionView
    operator_default: str = ""
    seek_supported: bool = False


# -- jobs & cleanup ------------------------------------------------------------------


class JobItemView(_Model):
    session_id: str
    state: JobState
    stage_text: str
    progress: float | None = None
    error: ErrorDetail | None = None


class JobView(_Model):
    id: str
    kind: JobKind
    state: JobState
    created_at: int
    finished_at: int | None = None
    batch: bool = False
    items: list[JobItemView]


class CleanupScopeView(_Model):
    id: CleanupScope
    label: str
    desc: str
    location: str
    available: int
    total: int
    reason: str | None = None


class PlanObjectView(_Model):
    path: str
    bytes: int


class PlanItemView(_Model):
    session_id: str
    source_session_id: str | None = None
    objects: list[PlanObjectView]
    bytes: int


class BlockedItemView(_Model):
    session_id: str
    reason: str


class RiskView(_Model):
    code: str
    level: Literal["danger", "warn", "info"]
    requires_ack: bool
    session_ids: list[str] = Field(default_factory=list)
    message: str
    ack: str | None = None


class CleanupPlanView(_Model):
    plan_id: str
    scope: CleanupScope
    scope_label: str
    target_location: str
    remote_root: str
    robot_host: str
    created_at: int
    expires_at: int
    items: list[PlanItemView]
    blocked: list[BlockedItemView]
    risks: list[RiskView]
    total_bytes: int


class DataSummaryView(_Model):
    """Pushed over WS (`delta` topic `data`) so pages refresh lists when `library_rev` changes."""

    counts: TodoCountsView
    robot_online: bool
    recording_gate_active: bool
    active_jobs: int = 0
    library_rev: int = 0


# -- requests & results --------------------------------------------------------------


class SupplementRequest(_Model):
    outcome: str
    wearer: str
    note: str = ""


class ArchiveRequest(_Model):
    confirmed: bool = False
    operator: str = ""
    location: str = ""


class QcAckRequest(_Model):
    acked: bool


class QcL3Request(_Model):
    key: str | None = None
    checked: bool = False
    all: list[str] | None = None


class QcSaveRequest(_Model):
    conclusion: str | None = None
    reason: str = ""
    ranges: str = ""
    operator: str = ""


class JobCreateRequest(_Model):
    kind: Literal["transfer", "replay_build", "smooth"]
    targets: list[str]
    options: dict[str, Any] = Field(default_factory=dict)


class CleanupScopesRequest(_Model):
    targets: list[str]
    derived: list[str] = Field(default_factory=list)


class CleanupPlanRequest(_Model):
    scope: CleanupScope
    targets: list[str]


class CleanupExecuteRequest(_Model):
    ack_risks: list[str] = Field(default_factory=list)
    confirm_text: str = ""


class DataCommandResult(_Model):
    ok: bool = True
    job_id: str | None = None
    accepted: int | None = None
    skipped: list[NoticeItemView] = Field(default_factory=list)
    revision: int | None = None
    already: bool | None = None
    batch: str | None = None
    redo: int | None = None
    batch_closed: bool | None = None


DataErrorDetail.model_rebuild()
