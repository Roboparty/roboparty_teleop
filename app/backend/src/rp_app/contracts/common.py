"""Shared vocabulary: literal enums and leaf models reused across contract modules."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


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


class KeyHint(BaseModel):
    dev: str
    key: str
