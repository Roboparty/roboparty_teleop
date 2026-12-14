"""Status bar, telemetry, preview, and activity log views."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from .common import ChannelId, LogLevel, Tone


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
