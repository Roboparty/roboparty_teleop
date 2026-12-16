"""Account seats: which session may operate each account, live connection counts, and the offline grace timer."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import time

from ..store.database import AppStore
from .sessions import Clock, from_iso, to_iso, utc_now

# A session that has just logged in or occupied the seat but has not opened its live stream yet gets at least
# this long to connect, so a zero grace setting cannot release the seat between the REST call and the WS handshake.
FIRST_CONNECT_WINDOW_S = 10.0


@dataclass
class Seat:
    account: str
    holder: str | None = None
    last_holder: str | None = None
    release_reason: str | None = None
    grace_expires_at: datetime | None = None


class AccountSeats:
    """Pure seat bookkeeping; validity of the sessions involved is judged by the caller (`AuthService`)."""

    def __init__(
        self, store: AppStore, *, grace_s: float, on_grace_expired: Callable[[str, str], None], clock: Clock = utc_now
    ) -> None:
        self._store = store
        self._clock = clock
        self.grace_s = grace_s
        self._on_grace_expired = on_grace_expired
        self._seats: dict[str, Seat] = {
            row["account"]: Seat(
                account=row["account"],
                holder=row["session_id"],
                last_holder=row["last_holder"],
                release_reason=row["release_reason"],
                grace_expires_at=from_iso(row["grace_expires_at"]) if row["grace_expires_at"] else None,
            )
            for row in store.list_auth_seats()
        }
        self._connections: dict[str, Counter[str]] = {}
        self._grace_handles: dict[str, asyncio.TimerHandle] = {}
        self._grace_deadlines: dict[str, float] = {}

    # -- seat state -------------------------------------------------------------------

    def get(self, account: str) -> Seat:
        return self._seats.setdefault(account, Seat(account=account))

    def all(self) -> list[Seat]:
        return list(self._seats.values())

    def take(self, account: str, session_id: str) -> None:
        """Make ``session_id`` the holder and the last holder; clears any earlier release reason."""
        seat = self.get(account)
        if seat.holder and seat.holder != session_id:
            self.cancel_grace(seat.holder)
        seat.holder = session_id
        seat.last_holder = session_id
        seat.release_reason = None
        seat.grace_expires_at = None
        self._persist(seat)

    def release(self, account: str, reason: str, *, forget: str | None = None) -> None:
        """Free the seat with ``reason``; ``forget`` also drops that session as last holder (no auto-restore)."""
        seat = self.get(account)
        if seat.holder:
            self.cancel_grace(seat.holder)
        seat.holder = None
        seat.grace_expires_at = None
        seat.release_reason = reason
        if forget is not None and seat.last_holder == forget:
            seat.last_holder = None
        self._persist(seat)

    def forget(self, account: str, session_id: str) -> None:
        seat = self.get(account)
        if seat.last_holder == session_id:
            seat.last_holder = None
            self._persist(seat)

    def _persist(self, seat: Seat) -> None:
        self._store.save_auth_seat(
            seat.account,
            session_id=seat.holder,
            last_holder=seat.last_holder,
            release_reason=seat.release_reason,
            grace_expires_at=to_iso(seat.grace_expires_at) if seat.grace_expires_at else None,
        )

    # -- live connections ---------------------------------------------------------------

    def connect(self, session_id: str, client_id: str) -> None:
        self._connections.setdefault(session_id, Counter())[client_id] += 1
        self.cancel_grace(session_id)
        for seat in self._seats.values():
            if seat.holder == session_id and seat.grace_expires_at is not None:
                seat.grace_expires_at = None
                self._persist(seat)

    def disconnect(self, session_id: str, client_id: str) -> None:
        counts = self._connections.get(session_id)
        if counts is None or counts[client_id] <= 0:
            return
        counts[client_id] -= 1
        if counts[client_id] <= 0:
            del counts[client_id]
        if not counts:
            self._connections.pop(session_id, None)

    def drop_connections(self, session_id: str) -> list[str]:
        """Forget every connection of an ended session; returns its client ids."""
        return list(self._connections.pop(session_id, Counter()))

    def is_online(self, session_id: str) -> bool:
        return bool(self._connections.get(session_id))

    def client_ids(self, session_id: str) -> list[str]:
        return list(self._connections.get(session_id, ()))

    # -- offline grace --------------------------------------------------------------------

    def arm_grace(
        self, account: str, session_id: str, *, first_connect: bool = False, expires_at: datetime | None = None
    ) -> None:
        """Persist the offline deadline and resume its remaining time after a restart."""
        delay = max(self.grace_s, FIRST_CONNECT_WINDOW_S) if first_connect else self.grace_s
        deadline = expires_at or (self._clock() + timedelta(seconds=delay))
        self.cancel_grace(session_id)
        seat = self.get(account)
        seat.grace_expires_at = deadline
        self._persist(seat)
        delay = (deadline - self._clock()).total_seconds()
        if delay <= 0:
            self._on_grace_expired(account, session_id)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # Synchronous inspection does not start timers.

        def _fire() -> None:
            self._grace_handles.pop(session_id, None)
            self._grace_deadlines.pop(session_id, None)
            self._on_grace_expired(account, session_id)

        self._grace_deadlines[session_id] = time.monotonic() + delay
        self._grace_handles[session_id] = loop.call_later(delay, _fire)

    def cancel_grace(self, session_id: str) -> None:
        handle = self._grace_handles.pop(session_id, None)
        self._grace_deadlines.pop(session_id, None)
        if handle is not None:
            handle.cancel()

    def grace_remaining(self, session_id: str) -> float | None:
        deadline = self._grace_deadlines.get(session_id)
        return None if deadline is None else max(0.0, round(deadline - time.monotonic(), 1))

    def stop(self) -> None:
        for handle in self._grace_handles.values():
            handle.cancel()
        self._grace_handles.clear()
        self._grace_deadlines.clear()
