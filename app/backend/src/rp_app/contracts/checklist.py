"""Readiness checklist items and their embedded device/service control views."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import (
    AuxState,
    BoardServiceActionId,
    BoardServiceState,
    DeviceId,
    KeyHint,
    PicoServiceActionId,
    PicoServiceState,
    RobotControlActionId,
    RobotMode,
)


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
