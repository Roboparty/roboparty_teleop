"""Persisted manual acknowledgements: expiry, activity renewal, and dependent invalidation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, get_args

from ..store.database import AppStore


AckItem = Literal["robotReady", "calibrated", "previewOk"]
ACK_ITEMS: tuple[AckItem, ...] = get_args(AckItem)
ACK_LABELS: dict[AckItem, str] = {"robotReady": "机器人已就绪", "calibrated": "头显内已校准", "previewOk": "预览正常"}

# A new or lost calibration must be re-verified in the live preview.
_DEPENDENTS: dict[AckItem, tuple[AckItem, ...]] = {"calibrated": ("previewOk",)}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val)
    except ValueError:
        return None


@dataclass(frozen=True)
class _Ack:
    batch_id: str | None
    valid_until: datetime | None

    def alive(self, now: datetime) -> bool:
        return self.valid_until is None or self.valid_until > now


class AckBook:
    """In-memory view of checked acks, written through to the store.

    Only checked acks are held. Expired rows are simply treated as unchecked: they are filtered on load
    and never need to be written back, so reads stay side-effect free.
    """

    def __init__(self, store: AppStore, *, ttls: Mapping[AckItem, float]) -> None:
        self._store = store
        self._ttls = dict(ttls)
        now = _utc_now()
        self._acks: dict[AckItem, _Ack] = {}
        for item, row in store.get_acks().items():
            ack = _Ack(batch_id=row.get("batch_id"), valid_until=_parse_iso(row.get("valid_until")))
            if item in ACK_ITEMS and row.get("checked") and ack.alive(now):
                self._acks[item] = ack  # type: ignore[index]

    def is_checked(self, item: AckItem) -> bool:
        ack = self._acks.get(item)
        return ack is not None and ack.alive(_utc_now())

    def checked_items(self) -> frozenset[AckItem]:
        now = _utc_now()
        return frozenset(item for item, ack in self._acks.items() if ack.alive(now))

    def set_ack(self, item: AckItem, checked: bool, *, batch_id: str | None = None) -> None:
        if not checked:
            self.invalidate(item)
            return
        if not self.is_checked(item):
            self.invalidate(*_DEPENDENTS.get(item, ()))
        self._write(item, batch_id)

    def invalidate(self, *items: AckItem) -> None:
        for item in items:
            if self._acks.pop(item, None) is not None:
                self._store.set_ack(item, checked=False)
            self.invalidate(*_DEPENDENTS.get(item, ()))

    def renew(self) -> None:
        """Restart the TTL of every live expiring ack (called on operator activity)."""
        for item in self._ttls:
            if self.is_checked(item):
                self._write(item, self._acks[item].batch_id)

    def _write(self, item: AckItem, batch_id: str | None) -> None:
        ttl_s = self._ttls.get(item)
        valid_until = _utc_now() + timedelta(seconds=ttl_s) if ttl_s is not None else None
        self._acks[item] = _Ack(batch_id=batch_id, valid_until=valid_until)
        self._store.set_ack(
            item,
            checked=True,
            batch_id=batch_id,
            valid_until=valid_until.isoformat(timespec="seconds") if valid_until else None,
        )
