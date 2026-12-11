"""B5 Readiness facade: evaluates the checklist against live manual acknowledgements."""

from __future__ import annotations

from ..contracts import ChecklistItemView
from ..store.database import AppStore
from .acks import AckBook, AckItem
from .checklist import ReadinessFacts, evaluate_checklist


class ReadinessService:
    """Owns the manual acks (`robotReady` expires and renews on activity) and evaluates the 7-item checklist."""

    def __init__(self, store: AppStore, *, ack_ttl_s: float = 1800.0) -> None:
        self._acks = AckBook(store, ttls={"robotReady": ack_ttl_s})

    def evaluate(self, facts: ReadinessFacts) -> list[ChecklistItemView]:
        return evaluate_checklist(facts, self._acks.checked_items())

    def all_pass(self, facts: ReadinessFacts) -> bool:
        return all(item.pass_ for item in self.evaluate(facts))

    def is_checked(self, item: AckItem) -> bool:
        return self._acks.is_checked(item)

    def set_ack(self, item: AckItem, checked: bool, *, batch_id: str | None = None) -> None:
        """Set a manual ack; a newly checked or cleared `calibrated` also clears `previewOk`."""
        self._acks.set_ack(item, checked, batch_id=batch_id)

    def invalidate(self, *items: AckItem) -> None:
        """Clear acks together with their dependents (`calibrated` -> `previewOk`)."""
        self._acks.invalidate(*items)

    def touch_activity(self) -> None:
        """Extend `robotReady` validity while the operator is actively capturing."""
        self._acks.renew()
