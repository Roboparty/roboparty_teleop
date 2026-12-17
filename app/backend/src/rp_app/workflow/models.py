"""Shared domain models, grouped workflow state, constants, and pure helpers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Any

from ..contracts import ActivityLogEntryView, ConfirmPrompt, ErrorDetail, ReviewErrorView
from ..robotlink import BoardServiceOutcome, RecordingStatusFact, RobotControlOutcome


KEYS: dict[str, dict[str, str]] = {
    "record_start": {"keyboard": "B", "dj06": "右滑", "xbox": "B", "pico": "右 B"},
    "follow": {"keyboard": "A", "dj06": "实体 A", "xbox": "A", "pico": "右 A"},
    "restore": {"keyboard": "X", "dj06": "实体 B 短按", "xbox": "X", "pico": "左 X"},
    "stop_save": {"keyboard": "S", "dj06": "左滑", "xbox": "Y", "pico": "左 Y"},
}

AUX_LABELS: dict[str, str] = {"dj06": "DJ06", "xbox": "Xbox", "pico": "PICO 手柄"}

SOURCE_LABELS: dict[str, str] = {
    "keyboard": "操作员 (键盘)",
    "dj06": "穿戴者 (DJ06)",
    "gamepad": "穿戴者 (Xbox)",
    "pico": "穿戴者 (PICO)",
}


def format_mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def clock_hms() -> str:
    return time.strftime("%H:%M:%S")


def default_batch_name() -> str:
    now = datetime.now()
    slot = "上午" if now.hour < 12 else "下午" if now.hour < 18 else "晚上"
    return f"{now.strftime('%Y%m%d')}-{slot}"


def trial_task_name() -> str:
    return "trial_" + time.strftime("%H%M%S")


def with_log_path(message: str, log_path: str | None) -> str:
    if log_path and log_path not in message:
        return f"{message}; 日志: {log_path}"
    return message


def batch_done_count(batch: dict[str, Any]) -> int:
    return sum(
        1
        for segment in batch.get("segments", [])
        if segment.get("origin") != "external" and segment.get("status") in ("accepted", "deferred")
    )


def describe_save_issue(result: str, missing_topics: list[str]) -> ReviewErrorView | None:
    if result == "incomplete":
        return ReviewErrorView(
            title="保存不完整",
            reason="板端录制未能完整写入 (incomplete), 数据已保留但默认不直接使用.",
            advice="建议记录原因并标记需重采.",
        )
    if missing_topics:
        return ReviewErrorView(
            title="缺失话题",
            reason=f"结果已保存, 但缺少话题: {', '.join(missing_topics)}.",
            advice="该段通常需要重采.",
        )
    return None


class WorkflowError(Exception):
    def __init__(
        self,
        code: str,
        obj: str,
        problem: str,
        next_step: str = "",
        *,
        status_code: int = 400,
    ) -> None:
        super().__init__(problem)
        self.status_code = status_code
        self.detail = ErrorDetail(code=code, object=obj, problem=problem, next_step=next_step)


class ConfirmRequiredError(Exception):
    def __init__(self, prompt: ConfirmPrompt) -> None:
        super().__init__(prompt.text)
        self.prompt = prompt


@dataclass
class ConfirmRecord:
    cmd: str
    scope_key: str
    expires_mono: float
    fingerprint: tuple[Any, ...]


@dataclass
class ActiveSegment:
    seq: int
    trial: bool
    request_id: str
    run_id: str | None = None
    session_id: str = ""
    origin: str = "page"
    followed: bool = False
    started_at_hms: str = ""
    started_mono: float = field(default_factory=time.monotonic)
    marks: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class PendingReview:
    seq: int
    trial: bool
    session_id: str
    duration_s: float
    result: str
    counts_final: bool
    missing_topics: list[str]
    marks: list[dict[str, Any]]
    opened: bool = False


@dataclass
class CalibrationState:
    stage: int = 1  # 1 ready | 2 countdown | 3 collecting | 4 waiting | 5 done/failed
    ready: bool = False
    countdown: int | None = None
    pose: str = "V-Pose"
    progress: int = 0
    failed: str | None = None


@dataclass
class OrphanRecording:
    session_id: str
    takeover: bool


@dataclass
class BatchState:
    """Batch metadata, wearer roster, and end-of-batch wizard progress."""

    wearers: list[str]
    last_wearer: str
    shortcuts_enabled: bool
    batch: dict[str, Any] = field(default_factory=dict)
    old_batch: dict[str, Any] | None = None
    applying: str | None = None
    wizard: dict[str, Any] | None = None

    def done_count(self) -> int:
        return batch_done_count(self.batch)

    def trial_done(self) -> bool:
        return bool(
            self.batch.get("trial")
            and any(segment.get("origin") != "external" for segment in self.batch["segments"])
        )


@dataclass
class TeleopState:
    """Teleoperation phase, transition timers, input fault, and hardware gate tasks."""

    phase: str = "standby"  # standby | following | restoring | hold
    restore_required: bool = False  # The next segment requires a return to standby.
    transition_until_mono: float = 0.0
    transition_timer: asyncio.Task[None] | None = None
    input_fault_channel: str | None = None
    last_task: str | None = None
    desired_hw_unlocked: bool = False
    hw_gate_task: asyncio.Task[None] | None = None
    hw_restore_task: asyncio.Task[None] | None = None

    def in_transition(self) -> bool:
        return self.phase == "following" and time.monotonic() < self.transition_until_mono


@dataclass
class RecordingState:
    """Board recording status, active segment ownership, orphan tracking, and pending review."""

    fact: RecordingStatusFact = field(default_factory=RecordingStatusFact)
    was_recording: bool = False
    frozen_elapsed_s: float | None = None
    last_finished_session_id: str = ""
    orphan: OrphanRecording | None = None
    seg: ActiveSegment | None = None
    result_unknown: bool = False
    early_finish: RecordingStatusFact | None = None
    review: PendingReview | None = None
    start_timeout_timer: asyncio.Task[None] | None = None

    def matching_segment(self, fact: RecordingStatusFact) -> ActiveSegment | None:
        seg = self.seg
        if seg and seg.request_id and seg.request_id == fact.request_id:
            if not seg.session_id or not fact.session_id or seg.session_id == fact.session_id:
                return seg
        return None

    def segment_has_live_owner(
        self,
        segment: ActiveSegment,
        *,
        teleop_status: str,
        teleop_run_id: str | None,
    ) -> bool:
        return bool(segment.run_id and teleop_status == "running" and segment.run_id == teleop_run_id)

    def is_recording_like(self, *, teleop_status: str, teleop_run_id: str | None) -> bool:
        return (
            self.seg is not None
            and self.segment_has_live_owner(self.seg, teleop_status=teleop_status, teleop_run_id=teleop_run_id)
            and self.orphan is None
            and (
                (self.fact.state == "recording" and self.matching_segment(self.fact) is not None)
                or (self.fact.state == "unknown" and self.was_recording)
            )
        )

    def current_elapsed_s(self) -> float:
        if self.fact.state in ("recording", "saving") and self.fact.elapsed_seconds > 0:
            return self.fact.elapsed_seconds
        if self.fact.state in ("saving", "unknown") and self.frozen_elapsed_s is not None:
            return self.frozen_elapsed_s
        if self.seg is not None:
            return max(0.0, time.monotonic() - self.seg.started_mono)
        return 0.0


@dataclass
class DeviceOpsState:
    """Board service operations, robot enablement controls, PICO service state, and calibration."""

    robot_mode: str | None = None
    robot_controls_inflight: dict[object, str] = field(default_factory=dict)
    robot_control_last: RobotControlOutcome | None = None
    board_service_busy_action: str | None = None
    board_service_last: BoardServiceOutcome | None = None
    pico_service_busy_action: str | None = None
    calib: CalibrationState | None = None

    def robot_control_busy_action(self) -> str | None:
        return next(reversed(self.robot_controls_inflight.values()), None)


@dataclass
class ActivityState:
    """In-flight commands, disk/link transition latches, activity log, and alert dedup set."""

    pending_cmds: set[str] = field(default_factory=set)
    disk_low: bool = False
    disk_checked_once: bool = False
    prev_ready: bool = False
    prev_link_ok: bool = False
    log_seq: int = 0
    log: list[ActivityLogEntryView] = field(default_factory=list)
    active_alerts: set[str] = field(default_factory=set)


@dataclass
class WorkflowState:
    """Grouped runtime state owned by CaptureWorkflowEngine."""

    batch: BatchState
    device_ops: DeviceOpsState = field(default_factory=DeviceOpsState)
    teleop: TeleopState = field(default_factory=TeleopState)
    recording: RecordingState = field(default_factory=RecordingState)
    activity: ActivityState = field(default_factory=ActivityState)
