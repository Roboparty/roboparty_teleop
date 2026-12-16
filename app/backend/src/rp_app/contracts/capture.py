"""Capture flow views: batch, precheck, beats, segment, review, calibration, wrap-up wizard."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import KeyHint
from .checklist import BoardServiceView


class TaskOptionView(BaseModel):
    id: str
    name: str
    done: int
    target: int
    title: str = ""
    source: Literal["local", "platform"] = "platform"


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
    task_title: str | None = None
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
    task_title: str = ""
    task_done: int
    task_target: int
    target: int | None = None
    meta: BatchMetaView = Field(default_factory=BatchMetaView)
    meta_locked: list[Literal["instruction", "scene", "hands", "max_sec"]] = Field(default_factory=list)
    task_device: str | None = None
    device_block: str | None = None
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


class WizardTaskProgressView(BaseModel):
    added: int
    done: int
    target: int
    offline: bool = False
    text: str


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
    task_progress: WizardTaskProgressView | None = None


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
