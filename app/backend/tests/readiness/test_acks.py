"""Manual readiness acknowledgements: expiry, invalidation cascade, and renewal."""

from __future__ import annotations

from datetime import timedelta

import pytest

from rp_app.readiness import acks as acks_mod
from rp_app.readiness.acks import AckBook
from rp_app.store.database import AppStore


def test_expired_ack_reads_unchecked_without_write_and_is_dropped_on_reload(store: AppStore) -> None:
    book = AckBook(store, ttls={"robotReady": 0.0})
    book.set_ack("robotReady", True, batch_id="b1")

    assert book.is_checked("robotReady") is False
    assert "robotReady" not in book.checked_items()
    assert store.get_acks()["robotReady"]["checked"] is True  # reads never write
    assert AckBook(store, ttls={"robotReady": 0.0}).is_checked("robotReady") is False


def test_calibration_change_voids_preview_but_recheck_keeps_it(store: AppStore) -> None:
    book = AckBook(store, ttls={})
    book.set_ack("calibrated", True)
    book.set_ack("previewOk", True)

    book.set_ack("calibrated", True)  # re-asserting an already live calibration changes nothing
    assert book.checked_items() == {"calibrated", "previewOk"}

    book.invalidate("calibrated")
    assert book.checked_items() == frozenset()
    assert store.get_acks()["previewOk"]["checked"] is False

    book.set_ack("previewOk", True)
    book.set_ack("calibrated", True)  # a new calibration must be re-verified in preview
    assert book.checked_items() == {"calibrated"}


def test_renew_extends_only_expiring_acks(store: AppStore, monkeypatch: pytest.MonkeyPatch) -> None:
    book = AckBook(store, ttls={"robotReady": 60.0})
    book.set_ack("robotReady", True, batch_id="b1")
    book.set_ack("calibrated", True)
    before = store.get_acks()["robotReady"]["valid_until"]

    real_now = acks_mod._utc_now
    monkeypatch.setattr(acks_mod, "_utc_now", lambda: real_now() + timedelta(seconds=30))
    book.renew()

    rows = store.get_acks()
    assert rows["robotReady"]["valid_until"] > before
    assert rows["robotReady"]["batch_id"] == "b1"
    assert rows["calibrated"]["valid_until"] is None
