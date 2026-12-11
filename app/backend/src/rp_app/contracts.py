"""Pydantic v2 contracts for REST API, view models, and WebSocket stream messages."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


Tone = Literal["neutral", "primary", "busy", "success", "warn", "error"]
LogLevel = Literal["info", "ok", "warn", "error"]
DeviceId = Literal["pnlink", "pico"]
RobotMode = Literal["web", "board"]
RobotControlActionId = Literal["enable", "reset", "start_inference", "stop_inference", "disable"]
BoardServiceActionId = Literal["check", "start", "stop"]
BoardServiceState = Literal["unknown", "stopped", "partial", "running"]
PicoServiceActionId = Literal["check", "start"]
PicoServiceState = Literal["unknown", "not_installed", "stopped", "starting", "running", "failed"]
PageMode = Literal["not_ready", "ready", "capturing", "saving", "review"]
AuxState = Literal["none", "connected", "disconnected"]
ChannelId = Literal["body", "left", "right"]


class ErrorDetail(BaseModel):
    code: str
    object: str
    problem: str
    next_step: str


class ConfirmPrompt(BaseModel):
    code: str
    title: str
    text: str
    confirm_label: str = "确认"
    token: str
    rev: int
    resolve_cmd: str | None = None


class CommandRequest(BaseModel):
    command_id: str | None = None
    confirm_token: str | None = None
    who: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class TaskCreateRequest(BaseModel):
    id: str
    name: str
    target: int
    base_done: int = 0


class CommandReceipt(BaseModel):
    command_id: str
    command: str
    status: Literal["accepted", "confirmed", "failed", "unknown"]
    rev: int
    data: dict[str, Any] = Field(default_factory=dict)
    error: ErrorDetail | None = None


class ConfirmRequiredResponse(BaseModel):
    code: Literal["confirm_required"] = "confirm_required"
    confirm: ConfirmPrompt


class KeyHint(BaseModel):
    dev: str
    key: str


class ActionSpec(BaseModel):
    act: Literal["cmd", "nav", "ui"]
    label: str
    cmd: str | None = None
    target: str | None = None
    ui: str | None = None
    primary: bool = False
    keys: list[KeyHint] = Field(default_factory=list)
    title: str | None = None
    busy: bool = False
    disabled: bool = False


class CheckProblem(BaseModel):
    object: str | None = None
    text: str
    processing: bool = False


class CheckToggle(BaseModel):
    field: str
    label: str
    checked: bool
    disabled: bool = False


class AuxDeviceView(BaseModel):
    name: str
    state: AuxState


class DeviceSelectView(BaseModel):
    value: DeviceId | None = None
    state: Literal["none", "connecting", "connected", "failed"] = "none"
    ok: bool = False
    locked: bool = False
    lock_reason: str = ""


class PicoServiceView(BaseModel):
    installed: bool = False
    state: PicoServiceState = "unknown"
    managed_by_app: bool = False
    busy: bool = False
    busy_action: PicoServiceActionId | None = None
    pc_server_ips: list[str] = Field(default_factory=list)
    checked_at: str = ""
    message: str = ""
    log_path: str | None = None
    can_start: bool = False
    start_reason: str | None = None


class RobotControlStepReceipt(BaseModel):
    service: str
    label: str
    status: Literal["succeeded", "accepted", "failed", "unknown", "skipped"]
    message: str


class RobotControlLastResult(BaseModel):
    action: RobotControlActionId
    label: str
    status: Literal["succeeded", "failed", "unknown"]
    message: str
    updated_at: str
    steps: list[RobotControlStepReceipt] = Field(default_factory=list)


class RobotControlButton(BaseModel):
    action: RobotControlActionId
    label: str
    group: Literal["normal", "stop"]
    enabled: bool
    busy: bool = False
    reason: str | None = None


class EnableSelectView(BaseModel):
    value: RobotMode | None = None
    ok: bool = False
    busy: bool = False
    busy_action: RobotControlActionId | None = None
    locked: bool = False
    lock_reason: str = ""
    controls: list[RobotControlButton] = Field(default_factory=list)
    last_result: RobotControlLastResult | None = None


class BoardSessionView(BaseModel):
    name: str
    alive: bool


class BoardServiceLastResult(BaseModel):
    action: BoardServiceActionId
    label: str
    status: Literal["succeeded", "failed", "unknown"]
    message: str
    updated_at: str
    log_path: str | None = None


class BoardServiceView(BaseModel):
    ssh_ok: bool | None = None
    state: BoardServiceState = "unknown"
    sessions: list[BoardSessionView] = Field(default_factory=list)
    busy: bool = False
    busy_action: BoardServiceActionId | None = None
    checked_at: str = ""
    message: str = ""
    can_start: bool = False
    start_reason: str | None = None
    can_stop: bool = False
    stop_reason: str | None = None
    default_ego: bool = False
    requires_password: bool = True
    robot_user: str = "robo"
    robot_host: str = "192.168.137.250"
    last_result: BoardServiceLastResult | None = None


class ChecklistItemView(BaseModel):
    id: str
    no: int
    name: str
    method: str
    pass_: bool = Field(alias="pass")
    blocked: str | None = None
    summary: str = ""
    problem: CheckProblem | None = None
    hint: str = ""
    actions: list[ActionSpec] = Field(default_factory=list)
    check: CheckToggle | None = None
    board_services: BoardServiceView | None = None
    device_select: DeviceSelectView | None = None
    pico_service: PicoServiceView | None = None
    enable_select: EnableSelectView | None = None
    aux: list[AuxDeviceView] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True)


class TaskOptionView(BaseModel):
    id: str
    name: str
    done: int
    target: int


class BatchView(BaseModel):
    id: str
    name: str
    state: Literal["draft", "open", "ending", "closed"]
    wearer: str
    task: str | None = None
    task_id: str | None = None
    trial: bool = False
    plan: int | None = None
    device: str = "—"
    done: int = 0
    redo: int = 0
    deferred: int = 0
    total: int = 0
    task_done: int | None = None
    task_target: int | None = None
    task_options: list[TaskOptionView] = Field(default_factory=list)
    task_editable: bool = False
    task_lock: str = ""
    end_blocked: str | None = None


class DiskSummaryView(BaseModel):
    board_gb: float | None = None
    local_gb: float
    per_seg_gb: float
    segs: int | None = None
    low: bool = False
    message: str = ""


class OldBatchNoticeView(BaseModel):
    name: str
    pending: int


class BatchMetaView(BaseModel):
    instruction: str = ""
    scene: str = ""
    hands: Literal["left", "right", "both"] = "both"
    max_sec: int | None = None
    note: str = ""


class PrecheckView(BaseModel):
    disk: DiskSummaryView
    old: OldBatchNoticeView | None = None
    task_id: str
    task: str
    task_done: int
    task_target: int
    target: int | None = None
    meta: BatchMetaView = Field(default_factory=BatchMetaView)
    wearer: str
    wearers: list[str]
    calib_word: str
    applying: str | None = None


class BeatStepView(BaseModel):
    n: int
    label: str
    state: Literal["pending", "next", "active", "processing", "done"]
    meta: str = ""
    tone: Literal["warn"] | None = None


class FlowButtonView(BaseModel):
    cmd: str | None = None
    label: str
    enabled: bool = True
    processing: bool = False
    reason: str | None = None
    tone: Literal["warn"] | None = None
    keys: list[KeyHint] = Field(default_factory=list)


class BeatsView(BaseModel):
    step: int
    steps: list[BeatStepView]
    primary: FlowButtonView | None = None
    alt: FlowButtonView | None = None
    note: str | None = None
    note_warn: bool = False
    primary_first: bool = False


class SegmentActiveView(BaseModel):
    seq: int
    trial: bool
    session_id: str = ""
    elapsed_s: float = 0.0
    elapsed_at_ms: int | None = None
    running: bool = False


class MarkEntryView(BaseModel):
    tag: str
    at: str
    elapsed_s: float
    note: str = ""


class ReviewErrorView(BaseModel):
    title: str
    reason: str
    advice: str


class ReviewView(BaseModel):
    seq: int
    trial: bool
    session_id: str
    duration_s: float
    duration_text: str
    result: str
    counts_final: bool
    missing_topics: list[str] = Field(default_factory=list)
    marks: list[MarkEntryView] = Field(default_factory=list)
    opened: bool = False
    error: ReviewErrorView | None = None
    pending: Literal["accept", "defer", "redo"] | None = None
    wearer: str
    trial_batch: bool = False
    robot_following: bool = False
    robot_restoring: bool = False


class StatusPillView(BaseModel):
    text: str
    tone: Tone
    name: str | None = None
    timer: bool = False
    stale: bool = False
    elapsed_s: float = 0.0
    elapsed_at_ms: int | None = None
    running: bool = False


class PublishSwitchView(BaseModel):
    on: bool
    processing: bool = False


class StatusbarView(BaseModel):
    ready: StatusPillView
    robot: StatusPillView
    input: StatusPillView
    aux: StatusPillView | None = None
    teleop: StatusPillView
    recording: StatusPillView
    telemetry: StatusPillView
    publish: PublishSwitchView
    todo: int = 0


class TelemetryChannelView(BaseModel):
    ch: ChannelId
    name: str
    state: Literal["live", "stale", "na"]
    hz: float | None = None
    age_ms: int | None = None


class PreviewView(BaseModel):
    available: bool = False
    url: str | None = None
    state: Literal["starting", "running", "failed", "stopped"] = "stopped"
    error: str = ""
    human: bool = False
    robot_follow: bool = False
    held_ch: ChannelId | None = None
    publish_off: bool = True
    device: str | None = None
    mock_mode: bool = False


class ActivityLogEntryView(BaseModel):
    id: int
    time: str
    who: str
    text: str
    level: LogLevel


class MoreGuardView(BaseModel):
    enabled: bool
    reason: str | None = None


class MoreMenuView(BaseModel):
    wrap_up: MoreGuardView
    recalibrate: MoreGuardView
    change_wearer: MoreGuardView
    stop_board_services: MoreGuardView
    recalib_label: str


class CalibrationView(BaseModel):
    stage: int  # 1..5
    ready: bool = False
    countdown: int | None = None
    pose: str = "V-Pose"
    progress: int = 0
    failed: str | None = None


class WizardStep1View(BaseModel):
    pass_: bool = Field(alias="pass")
    text: str
    wrap_up: bool = False

    model_config = ConfigDict(populate_by_name=True)


class WizardSummaryView(BaseModel):
    batch: str
    task: str | None = None
    trial: bool = False
    segments: int = 0
    success: int = 0
    failed: int = 0
    interrupted: int = 0
    deferred: int = 0
    redo: int = 0
    upload: int = 0


class WizardView(BaseModel):
    step1: WizardStep1View
    robot_supported: bool = False
    exited: bool = False
    exiting: bool = False
    board_closed: bool = False
    board_services: BoardServiceView | None = None
    summary: WizardSummaryView


class DiskAlertBannerView(BaseModel):
    board_gb: float | None = None
    local_gb: float
    segs: int | None = None
    text: str


class OperatorView(BaseModel):
    holder_id: str | None = None
    connected_clients: int = 0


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


class StreamSnapshotMessage(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    rev: int
    data: AppSnapshot


class StreamDeltaMessage(BaseModel):
    type: Literal["delta"] = "delta"
    topic: Literal["capture", "operator", "telemetry"]
    rev: int
    data: dict[str, Any]


class StreamEventMessage(BaseModel):
    type: Literal["event"] = "event"
    event: Literal["control_event", "recording_finished", "command_receipt", "notice"]
    rev: int
    data: dict[str, Any]


StreamMessage = StreamSnapshotMessage | StreamDeltaMessage | StreamEventMessage


class StreamSchemaBundle(BaseModel):
    """Root envelope exported as JSON Schema for frontend TypeScript generation."""

    snapshot: AppSnapshot
    message: StreamMessage
    command_request: CommandRequest
    command_receipt: CommandReceipt
    confirm_required: ConfirmRequiredResponse
    error_detail: ErrorDetail
