"""B2 WebSocket stream envelopes and the schema bundle exported for frontend typegen."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .auth import SessionMessage, SessionView
from .common import ErrorDetail
from .commands import CommandReceipt, CommandRequest, ConfirmRequiredResponse
from .data import DataSummaryView
from .snapshot import AppSnapshot, CaptureStateView, OperatorView
from .tasks import (
    AccountView,
    TaskDetailView,
    TaskListView,
    TaskReportRetryView,
    TasksSummaryView,
    TaskSyncResultView,
)


class _Envelope(BaseModel):
    """Server-emitted stream envelope. `type` is always serialized, so the exported schema
    marks it required and clients can discriminate on it."""

    model_config = ConfigDict(json_schema_mode_override="serialization", json_schema_serialization_defaults_required=True)


class StreamSnapshotMessage(_Envelope):
    type: Literal["snapshot"] = "snapshot"
    rev: int
    data: AppSnapshot


class CaptureDeltaMessage(_Envelope):
    type: Literal["delta"] = "delta"
    topic: Literal["capture"]
    rev: int
    data: CaptureStateView


class OperatorDeltaMessage(_Envelope):
    type: Literal["delta"] = "delta"
    topic: Literal["operator"]
    rev: int
    data: OperatorView


class TasksDeltaMessage(_Envelope):
    type: Literal["delta"] = "delta"
    topic: Literal["tasks"]
    rev: int
    data: TasksSummaryView


class DataDeltaMessage(_Envelope):
    """Data page change signal: refresh lists when `library_rev` moves (data.md §2.3)."""

    type: Literal["delta"] = "delta"
    topic: Literal["data"]
    rev: int
    data: DataSummaryView


StreamDeltaMessage = Annotated[
    CaptureDeltaMessage | OperatorDeltaMessage | TasksDeltaMessage | DataDeltaMessage, Field(discriminator="topic")
]
StateTopic = Literal["capture", "operator", "tasks", "data"]


class StreamEventMessage(_Envelope):
    type: Literal["event"] = "event"
    event: Literal["control_event", "recording_finished", "command_receipt", "notice"]
    rev: int
    data: dict[str, Any]


StreamMessage = StreamSnapshotMessage | StreamDeltaMessage | StreamEventMessage | SessionMessage


class StreamSchemaBundle(BaseModel):
    """Root envelope exported as JSON Schema for frontend TypeScript generation."""

    snapshot: AppSnapshot
    message: StreamMessage
    command_request: CommandRequest
    command_receipt: CommandReceipt
    confirm_required: ConfirmRequiredResponse
    error_detail: ErrorDetail
    account: AccountView
    task_list: TaskListView
    task_detail: TaskDetailView
    task_sync_result: TaskSyncResultView
    task_report_retry: TaskReportRetryView
    session: SessionView
