"""Login session contracts: REST bodies, the per-session view and its stream envelope (auth.md §4, §7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


SessionMode = Literal["active", "watch"]
SeatReleaseReason = Literal["logout", "expired", "offline", "kicked"]
KickScope = Literal["seat", "all"]


class LoginRequest(BaseModel):
    username: str = Field(max_length=128)
    password: str = Field(max_length=256)


class PlaceView(BaseModel):
    """Where another session of the same account is (shown in the "已在另一处登录" dialog and hints)."""

    session_id: str
    ip: str
    agent: str
    created_at: str
    online: bool
    last_seen_at: str


class SessionView(BaseModel):
    """The caller's own login session; every field is derived by the backend (the frontend only renders)."""

    session_id: str
    account: str
    display_name: str
    created_at: str
    expires_at: str
    mode: SessionMode
    account_free: bool
    release_reason: SeatReleaseReason | None = None
    grace_s: float
    occupied_by: PlaceView | None = None
    others: list[PlaceView] = Field(default_factory=list)


class SessionMessage(BaseModel):
    """Per-connection stream message; not part of the `rev` sequence or the replay history."""

    model_config = ConfigDict(json_schema_mode_override="serialization", json_schema_serialization_defaults_required=True)

    type: Literal["session"] = "session"
    data: SessionView


class AdminSessionItem(BaseModel):
    session_id: str
    account: str
    mode: SessionMode
    ip: str
    agent: str
    created_at: str
    expires_at: str
    last_seen_at: str
    online: bool
    grace_remaining_s: float | None = None


class AdminSeatItem(BaseModel):
    account: str
    session_id: str | None = None
    last_holder: str | None = None
    release_reason: SeatReleaseReason | None = None


class AdminSessionList(BaseModel):
    sessions: list[AdminSessionItem]
    seats: list[AdminSeatItem]


class KickRequest(BaseModel):
    """Kick one session (`session_id`) or an account's seat holder / all its sessions (`account` + `scope`)."""

    session_id: str | None = None
    account: str | None = None
    scope: KickScope = "seat"

    @model_validator(mode="after")
    def _one_target(self) -> KickRequest:
        if bool(self.session_id) == bool(self.account):
            raise ValueError("specify exactly one of session_id or account")
        return self


class KickResponse(BaseModel):
    kicked_session_ids: list[str]
    account_released: bool
