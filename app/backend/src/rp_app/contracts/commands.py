"""REST command and task requests, receipts, and confirmation prompts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .common import ErrorDetail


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
