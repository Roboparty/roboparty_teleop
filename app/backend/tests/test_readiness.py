"""Readiness: manual ack lifecycle and robot-control button/guard consistency."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from rp_app.config import load_config
from rp_app.gateway.app import AppRuntime
from rp_app.readiness import acks as acks_mod
from rp_app.readiness.acks import AckBook
from rp_app.robotlink import CONTROL_BY_ID
from rp_app.store.database import AppStore
from rp_app.workflow.queries import build_robot_control_buttons


def _store(tmp_path: Path) -> AppStore:
    return AppStore(tmp_path / "app.db", seed_demo_tasks=False)


def test_expired_ack_reads_unchecked_without_write_and_is_dropped_on_reload(tmp_path: Path) -> None:
    store = _store(tmp_path)
    book = AckBook(store, ttls={"robotReady": 0.0})
    book.set_ack("robotReady", True, batch_id="b1")

    assert book.is_checked("robotReady") is False
    assert "robotReady" not in book.checked_items()
    assert store.get_acks()["robotReady"]["checked"] is True  # reads never write
    assert AckBook(store, ttls={"robotReady": 0.0}).is_checked("robotReady") is False


def test_calibration_change_voids_preview_but_recheck_keeps_it(tmp_path: Path) -> None:
    store = _store(tmp_path)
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


def test_renew_extends_only_expiring_acks(tmp_path: Path, monkeypatch) -> None:
    store = _store(tmp_path)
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


async def test_robot_control_buttons_follow_the_command_guard(tmp_path: Path) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    engine = rt.workflow
    try:
        await rt.start()
        await engine.execute_command("select_robot_mode", {"mode": "web"})

        def assert_consistent() -> None:
            for button in build_robot_control_buttons(engine):
                blocked = engine.guards.robot_control_block(CONTROL_BY_ID[button.action])
                assert button.enabled is (blocked is None)
                assert button.reason == (blocked.detail.problem if blocked else None)

        assert_consistent()
        engine.state.recording.seg = object()  # an unsettled segment blocks normal controls
        assert_consistent()
        buttons = {b.action: b for b in build_robot_control_buttons(engine)}
        assert buttons["reset"].enabled is False
        assert buttons["stop_inference"].enabled is True
    finally:
        engine.state.recording.seg = None
        await rt.stop()
