"""Login session records: token minting and hashing, persistence round-trip, validity and expiry timers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import re
import secrets
from typing import Any, Literal

from ..store.database import AppStore

logger = logging.getLogger(__name__)

COOKIE_NAME = "rp_session"
RevokeReason = Literal["logout", "kicked"]
SessionState = Literal["valid", "expired", "logout", "kicked"]
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_session_id() -> str:
    return f"ses_{secrets.token_hex(6)}"


def to_iso(dt: datetime) -> str:
    """Storage format: full-precision UTC ISO 8601."""
    return dt.astimezone(timezone.utc).isoformat()


def from_iso(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def to_view_iso(dt: datetime) -> str:
    """API format: local-offset ISO 8601 to the second (e.g. 2026-12-14T13:40:02+08:00)."""
    return dt.astimezone().isoformat(timespec="seconds")


_BROWSERS: tuple[tuple[str, str], ...] = (
    (r"Edg(?:e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"Firefox/|FxiOS/", "Firefox"),
    (r"Chrome/|CriOS/|Chromium/", "Chrome"),
    (r"Safari/", "Safari"),
)
_SYSTEMS: tuple[tuple[str, str], ...] = (
    (r"Windows", "Windows"),
    (r"iPhone|iPad|iPod", "iOS"),
    (r"Mac OS X|Macintosh", "macOS"),
    (r"Android", "Android"),
    (r"CrOS", "ChromeOS"),
    (r"Linux|X11", "Linux"),
)


def summarize_agent(user_agent: str | None) -> str:
    """Reduce a User-Agent to "浏览器 · 系统"; the raw string is never stored or returned."""
    ua = user_agent or ""
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, ua)), "未知浏览器")
    system = next((name for pattern, name in _SYSTEMS if re.search(pattern, ua)), "未知系统")
    return f"{browser} · {system}"


@dataclass
class AuthSession:
    session_id: str
    token_hash: str
    account: str
    display_name: str
    created_at: datetime
    expires_at: datetime
    last_seen_at: datetime
    client_ip: str = ""
    agent: str = ""
    revoked_at: datetime | None = None
    revoked_reason: RevokeReason | None = None
    # Expiry side effects (seat release, socket close) have run; keeps them exactly-once.
    ended: bool = False

    def state(self, now: datetime) -> SessionState:
        if self.revoked_reason is not None:
            return self.revoked_reason
        if now >= self.expires_at:
            return "expired"
        return "valid"

    def to_record(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "token_hash": self.token_hash,
            "account": self.account,
            "display_name": self.display_name,
            "created_at": to_iso(self.created_at),
            "expires_at": to_iso(self.expires_at),
            "client_ip": self.client_ip,
            "agent": self.agent,
            "last_seen_at": to_iso(self.last_seen_at),
        }

    @classmethod
    def from_record(cls, row: dict[str, Any]) -> AuthSession:
        reason = row.get("revoked_reason")
        return cls(
            session_id=row["session_id"],
            token_hash=row["token_hash"],
            account=row["account"],
            display_name=row["display_name"],
            created_at=from_iso(row["created_at"]),
            expires_at=from_iso(row["expires_at"]),
            last_seen_at=from_iso(row["last_seen_at"]),
            client_ip=row.get("client_ip") or "",
            agent=row.get("agent") or "",
            revoked_at=from_iso(row["revoked_at"]) if row.get("revoked_at") else None,
            revoked_reason=reason if reason in ("logout", "kicked") else None,
        )


class SessionRegistry:
    """In-memory index over `auth_sessions` (the table stays the source of truth across restarts)."""

    PURGE_AFTER = timedelta(days=7)
    TOUCH_WRITE_INTERVAL_S = 10.0

    def __init__(self, store: AppStore, *, ttl_s: float, clock: Clock, on_expire: Callable[[AuthSession], None]) -> None:
        self._store = store
        self._ttl = timedelta(seconds=ttl_s)
        self._clock = clock
        self._on_expire = on_expire
        self._by_id: dict[str, AuthSession] = {}
        self._by_hash: dict[str, str] = {}
        self._expiry_handles: dict[str, asyncio.TimerHandle] = {}
        self._last_touch_write: dict[str, datetime] = {}
        for row in store.list_auth_sessions():
            self._index(AuthSession.from_record(row))

    def _index(self, session: AuthSession) -> None:
        self._by_id[session.session_id] = session
        self._by_hash[session.token_hash] = session.session_id

    # -- queries ------------------------------------------------------------------

    def get(self, session_id: str | None) -> AuthSession | None:
        return self._by_id.get(session_id) if session_id else None

    def by_token(self, token: str | None) -> AuthSession | None:
        if not token:
            return None
        session_id = self._by_hash.get(hash_token(token))
        return self._by_id.get(session_id) if session_id else None

    def is_valid(self, session: AuthSession | None) -> bool:
        return session is not None and session.state(self._clock()) == "valid"

    def valid_sessions(self, account: str | None = None) -> list[AuthSession]:
        now = self._clock()
        return [
            s
            for s in self._by_id.values()
            if s.state(now) == "valid" and (account is None or s.account == account)
        ]

    # -- lifecycle ------------------------------------------------------------------

    def issue(self, *, account: str, display_name: str, client_ip: str, agent: str) -> tuple[AuthSession, str] | None:
        """Mint and persist a session; None if the write failed (no memory-only sessions are ever issued)."""
        now = self._clock()
        token = new_token()
        session = AuthSession(
            session_id=new_session_id(),
            token_hash=hash_token(token),
            account=account,
            display_name=display_name,
            created_at=now,
            expires_at=now + self._ttl,
            last_seen_at=now,
            client_ip=client_ip,
            agent=agent,
        )
        if not self._store.insert_auth_session(session.to_record()):
            return None
        self._index(session)
        self.arm_expiry(session)
        return session, token

    def revoke(self, session: AuthSession, reason: RevokeReason) -> None:
        now = self._clock()
        session.revoked_at = now
        session.revoked_reason = reason
        self._store.revoke_auth_session(session.session_id, revoked_at=to_iso(now), reason=reason)
        self.cancel_expiry(session.session_id)

    def touch(self, session: AuthSession, *, force_write: bool = False) -> None:
        """Record activity; the row is written at most every 10 s unless forced (display-only field)."""
        now = self._clock()
        session.last_seen_at = now
        last = self._last_touch_write.get(session.session_id)
        if force_write or last is None or (now - last).total_seconds() >= self.TOUCH_WRITE_INTERVAL_S:
            self._last_touch_write[session.session_id] = now
            self._store.touch_auth_session(session.session_id, to_iso(now))

    def arm_expiry(self, session: AuthSession) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # No loop (schema export, sync tests): expiry is still enforced lazily on every resolve.
        self.cancel_expiry(session.session_id)
        delay = max(0.0, (session.expires_at - self._clock()).total_seconds())

        def _fire() -> None:
            self._expiry_handles.pop(session.session_id, None)
            self._on_expire(session)

        self._expiry_handles[session.session_id] = loop.call_later(delay, _fire)

    def cancel_expiry(self, session_id: str) -> None:
        handle = self._expiry_handles.pop(session_id, None)
        if handle is not None:
            handle.cancel()

    def start(self) -> None:
        """Purge week-old records and re-arm expiry timers of sessions that are still valid."""
        cutoff = self._clock() - self.PURGE_AFTER
        self._store.purge_auth_sessions(to_iso(cutoff))
        for session in list(self._by_id.values()):
            if session.expires_at < cutoff or (session.revoked_at is not None and session.revoked_at < cutoff):
                self._by_id.pop(session.session_id, None)
                self._by_hash.pop(session.token_hash, None)
        for session in self.valid_sessions():
            self.arm_expiry(session)

    def stop(self) -> None:
        for handle in self._expiry_handles.values():
            handle.cancel()
        self._expiry_handles.clear()
