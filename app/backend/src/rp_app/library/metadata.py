"""Validate external metadata before it enters library rules and view assembly.

Unknown fields remain available for newer recorder versions. Known fields are strict so a
broken file is isolated by the adapter, with its filename and field error preserved.
"""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Count = Annotated[int, Field(ge=0)]
Timestamp = Annotated[int, Field(ge=0, le=2**63 - 1)]


class Metadata(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow", allow_inf_nan=False)


class Ego(Metadata):
    serial: str | None = None
    name: str | None = None
    firmware: str | None = None
    codec: str | None = None
    width: Count | None = None
    height: Count | None = None
    fps: float | None = None
    imu_rate: float | None = None


class Processing(Metadata):
    source: str | None = None
    method: str | None = None
    topic: str | None = None
    sigma_ms: float | None = None
    gap_ms: float | None = None


class Session(Metadata):
    schema_version: Count | None = None
    session_id: str | None = None
    request_id: str | None = None
    path: str | None = None
    status: str | None = None
    error: str | None = None
    task: str | None = None
    start_time_ns: Timestamp | None = None
    closed_time_ns: Timestamp | None = None
    topics: list[str] | None = None
    message_counts: dict[str, Count] | None = None
    missing_topics: list[str] | None = None
    queue_dropped: Count | None = None
    ego_enabled: bool | None = None
    ego: Ego | None = None
    processing: Processing | None = None
    timezone: str | None = None
    timestamp_source: str | None = None


class Topic(Metadata):
    count: Count | None = None
    first_time_ns: Timestamp | None = None
    last_time_ns: Timestamp | None = None
    rate_hz: float | None = None
    max_interval_ms: float | None = None
    gaps_over_threshold: Count | None = None
    sequence_missing: Count | None = None
    nonfinite_values: dict[str, Count] | None = None


class Video(Metadata):
    frames: Count | None = None


class ReplayReport(Metadata):
    status: str | None = None
    signature: dict | None = None
    rrd_bytes: Count | None = None
    rrd_sha256: str | None = None
    warnings: list[str] | None = None
    topics: dict[str, Topic] | None = None
    videos: dict[str, Video] | None = None


class Joint(Metadata):
    joint: str
    rms_change_rad: float
    max_change_rad: float
    raw_max_step_rad: float
    smooth_max_step_rad: float
    raw_rms_step_rad: float
    smooth_rms_step_rad: float


class SmoothingReport(Processing):
    status: str | None = None
    joints: list[Joint] | None = None


class TransferSource(Metadata):
    files: dict[str, dict] | None = None
    metadata: dict | None = None


class Transfer(Metadata):
    status: str | None = None
    host: str | None = None
    remote_root: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    source: TransferSource | None = None
    files: list[dict] | None = None


MODELS = {"session.json": Session, "report.json": ReplayReport, "smoothing_report.json": SmoothingReport}


def metadata_error(name: str, data: dict, *, transfer: bool = False) -> str | None:
    model = Transfer if transfer else MODELS.get(name)
    if model is None:
        return None
    try:
        model.model_validate(data)
    except ValidationError as exc:
        return f"{name}: {exc}"
    return None


class RemoteRow(Session):
    name: str
    bytes: Count | None = None
    duration_s: float | None = None
    recorder_error: str | None = None


def isolate_remote_row(row: dict) -> dict:
    """A broken robot entry remains visible without poisoning the entire listing."""
    try:
        RemoteRow.model_validate(row)
    except ValidationError as exc:
        return {"name": row["name"], "status": "unreadable", "start_time_ns": 0,
                "bytes": None, "duration_s": None, "error": str(exc)}
    return row
