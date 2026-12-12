"""B2 WebSocket stream envelopes and the schema bundle exported for frontend typegen."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from .common import ErrorDetail
from .commands import CommandReceipt, CommandRequest, ConfirmRequiredResponse
from .snapshot import AppSnapshot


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
