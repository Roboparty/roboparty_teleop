"""Tests for B10 SQLite WAL store, write buffer, migrations, and immutable rp_teleop overlays."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
import sqlite3
import pytest
import yaml

from rp_app.config import load_config
from rp_app.store.database import AppStore
from rp_app.store.overlays import build_dds_overlay, build_teleop_overlay
from rp_app.store.schema import MIGRATIONS
from rp_app.store.sqlite import SQLiteEngine


@pytest.mark.parametrize("device", ["pnlink", "pico"])
def test_build_teleop_overlay_resolves_all_paths(tmp_path: Path, device: str) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    res = build_teleop_overlay(
        teleop_dir=cfg.teleop_dir,
        overlays_root=tmp_path / "overlays",
        device=device,
        task="pick_cup_v2",
        performance_dir=tmp_path / "perf",
    )
    assert res.config_path.is_file()
    assert res.recording_path.is_file()

    doc = yaml.safe_load(res.config_path.read_text(encoding="utf-8"))
    for key in ("robot", "hands", "body", "controller", "dj06", "gamepad", "recording"):
        val = doc[key]
        assert Path(val).is_absolute()
        assert Path(val).is_file()

    rec_doc = yaml.safe_load(res.recording_path.read_text(encoding="utf-8"))
    assert rec_doc["task"] == "pick_cup_v2"
    assert Path(doc["logging"]["performance_dir"]) == (tmp_path / "perf").resolve()

    # Deterministic immutable hash reuse.
    res2 = build_teleop_overlay(
        teleop_dir=cfg.teleop_dir,
        overlays_root=tmp_path / "overlays",
        device=device,
        task="pick_cup_v2",
        performance_dir=tmp_path / "perf",
    )
    assert res2.config_hash == res.config_hash


def test_build_dds_overlay(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path / "data")
    out = build_dds_overlay(teleop_dir=cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip="192.168.137.42")
    assert out.is_file()
    assert "192.168.137.42" in out.read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        build_dds_overlay(teleop_dir=cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip="not-an-ip")


def test_build_dds_overlay_template_change_produces_new_hash(tmp_path: Path) -> None:
    teleop_dir = tmp_path / "teleop"
    tpl_path = teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
    tpl_path.parent.mkdir(parents=True)
    xml_v1 = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">'
        "<transport_descriptors><transport_descriptor>"
        "<interfaceWhiteList><address>127.0.0.1</address></interfaceWhiteList>"
        "<maxMessageSize>65500</maxMessageSize>"
        "</transport_descriptor></transport_descriptors></profiles>\n"
    )
    tpl_path.write_text(xml_v1, encoding="utf-8")

    overlays_root = tmp_path / "overlays"
    out1 = build_dds_overlay(teleop_dir=teleop_dir, overlays_root=overlays_root, interface_ip="192.168.137.42")
    out1_again = build_dds_overlay(teleop_dir=teleop_dir, overlays_root=overlays_root, interface_ip="192.168.137.42")
    assert out1_again == out1

    tpl_path.write_text(xml_v1.replace("65500", "131000"), encoding="utf-8")
    out2 = build_dds_overlay(teleop_dir=teleop_dir, overlays_root=overlays_root, interface_ip="192.168.137.42")
    assert out2 != out1
    assert out2.parent != out1.parent
    content2 = out2.read_text(encoding="utf-8")
    assert "192.168.137.42" in content2
    assert "131000" in content2


def test_store_wal_append_only_and_task_rollup(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "app.db", seed_demo_tasks=False)
    try:
        store.upsert_task("t1", "pick_cup", 10, base_done=2)
        store.save_batch(
            {
                "id": "b1",
                "name": "20261208-下午",
                "task_id": "t1",
                "task": "pick_cup",
                "trial": False,
                "device": "pnlink",
                "target": 5,
                "wearer": "张三",
                "meta": {},
                "state": "closed",
                "started_at": "2026-12-08T05:00:00Z",
                "ended_at": "2026-12-08T06:00:00Z",
            }
        )
        store.save_segment(
            {
                "session_id": "20261208_140000_aaaaaaaa",
                "batch_id": "b1",
                "seq": 1,
                "trial": True,
                "origin": "page",
                "result": "saved",
                "counts_final": True,
                "missing_topics": [],
                "duration_s": 12.0,
                "status": "accepted",
            }
        )
        store.save_segment(
            {
                "session_id": "20261208_140100_bbbbbbbb",
                "batch_id": "b1",
                "seq": 2,
                "trial": False,
                "origin": "page",
                "result": "saved",
                "counts_final": True,
                "missing_topics": [],
                "duration_s": 8.5,
                "status": "pending",
            }
        )
        r1 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="成功", wearer="张三", tags=["抖动"], notes="第一次")
        r2 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="失败", wearer="张三", tags=[], notes="修订")
        assert (r1, r2) == (1, 2)

        tasks = store.list_tasks()
        assert tasks[0]["done"] == 3  # base_done(2) + accepted(1)
        segs = store.list_batch_segments("b1")
        assert len(segs) == 2
        assert segs[0]["completion"] == "失败"
        assert segs[0]["notes"] == "修订"
        assert segs[1]["completion"] is None
        assert segs[1]["wearer"] == ""
        assert segs[1]["tags"] == []
    finally:
        store.close()


def test_write_buffer_preserves_strict_fifo_and_recovers(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    store = AppStore(db_path, seed_demo_tasks=False)
    admin = sqlite3.connect(str(db_path))
    try:
        admin.execute(
            """
            CREATE TRIGGER block_k1 BEFORE INSERT ON settings
            WHEN NEW.key = 'k1'
            BEGIN
                SELECT RAISE(ABORT, 'simulated write failure');
            END;
            """
        )
        admin.commit()

        # First write fails and enters degraded mode.
        store.set_setting("k1", "first")
        assert store.write_degraded is True
        assert "simulated write failure" in store.last_write_error
        assert store.pending_write_count == 1

        # Subsequent writes that would succeed on their own must NOT bypass the failed head
        # or prematurely clear write_degraded.
        store.set_setting("k2", "second")
        store.set_setting("k1", "third")
        assert store.write_degraded is True
        assert store.pending_write_count == 3
        assert store.get_setting("k2") is None

        # Clear the fault; next write automatically flushes buffered writes in strict FIFO order.
        admin.execute("DROP TRIGGER block_k1")
        admin.commit()

        store.set_setting("k3", "fourth")
        assert store.write_degraded is False
        assert store.last_write_error == ""
        assert store.pending_write_count == 0
        assert store.get_setting("k1") == "third"
        assert store.get_setting("k2") == "second"
        assert store.get_setting("k3") == "fourth"
    finally:
        admin.close()
        store.close()


def test_write_buffer_overflow_preserves_queued_writes_and_reports_rejected_group(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db_path = tmp_path / "overflow.db"
    engine = SQLiteEngine(db_path, max_pending_writes=2)
    admin = sqlite3.connect(str(db_path))
    try:
        admin.execute(
            """
            CREATE TRIGGER block_settings BEFORE INSERT ON settings
            BEGIN
                SELECT RAISE(ABORT, 'simulated write failure');
            END;
            """
        )
        admin.commit()
        with caplog.at_level(logging.ERROR, logger="rp_app.store.sqlite"):
            for value in ("first", "second", "rejected"):
                assert engine.execute_write(
                    "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                    (value, '"value"', "now"),
                ) is False

        assert engine.pending_write_count == 2
        assert engine.write_buffer_overflow_count == 1
        assert "rejected 1 write group" in engine.last_write_error
        assert any("write buffer full" in rec.message for rec in caplog.records)

        admin.execute("DROP TRIGGER block_settings")
        admin.commit()
        assert engine.flush_buffered_writes() == 2
        assert engine.pending_write_count == 0
        assert engine.write_buffer_overflow_count == 1
        assert [row[0] for row in admin.execute("SELECT key FROM settings ORDER BY rowid")] == ["first", "second"]
    finally:
        admin.close()
        engine.close()


def test_replace_segment_marks_is_atomic(tmp_path: Path) -> None:
    db_path = tmp_path / "marks.db"
    store = AppStore(db_path, seed_demo_tasks=False)
    admin = sqlite3.connect(str(db_path))
    try:
        store.save_batch(
            {
                "id": "b1",
                "name": "batch-1",
                "task_id": None,
                "task": None,
                "trial": True,
                "device": "pnlink",
                "target": None,
                "wearer": "",
                "meta": {},
                "state": "open",
                "started_at": "2026-12-08T05:00:00Z",
                "ended_at": None,
            }
        )
        store.save_segment(
            {
                "session_id": "seg_1",
                "batch_id": "b1",
                "seq": 1,
                "trial": True,
                "origin": "page",
                "result": "saved",
                "counts_final": True,
                "missing_topics": [],
                "duration_s": 5.0,
                "status": "pending",
            }
        )
        store.replace_segment_marks(
            "seg_1",
            [
                {"tag": "orig_a", "note": "a", "elapsed_s": 1.0, "wall_time": "2026-12-08T05:00:01Z"},
                {"tag": "orig_b", "note": "b", "elapsed_s": 2.0, "wall_time": "2026-12-08T05:00:02Z"},
            ],
        )
        assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["orig_a", "orig_b"]

        admin.execute(
            """
            CREATE TRIGGER fail_bad_mark BEFORE INSERT ON marks
            WHEN NEW.tag = 'bad_mark'
            BEGIN
                SELECT RAISE(ABORT, 'mark insert failed');
            END;
            """
        )
        admin.commit()

        # Second INSERT fails -> entire DELETE + INSERTs transaction must roll back intact.
        store.replace_segment_marks(
            "seg_1",
            [
                {"tag": "new_ok", "note": "", "elapsed_s": 3.0, "wall_time": "2026-12-08T05:00:03Z"},
                {"tag": "bad_mark", "note": "", "elapsed_s": 4.0, "wall_time": "2026-12-08T05:00:04Z"},
            ],
        )
        assert store.write_degraded is True
        assert store.pending_write_count == 1
        assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["orig_a", "orig_b"]

        # Once recovered, flushing replays the entire replacement atomically.
        admin.execute("DROP TRIGGER fail_bad_mark")
        admin.commit()

        flushed = store.flush_buffered_writes()
        assert flushed == 1
        assert store.write_degraded is False
        assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["new_ok", "bad_mark"]
    finally:
        admin.close()
        store.close()


def test_migration_v1_to_v2_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_path))
    try:
        v1_version, v1_script = MIGRATIONS[0]
        assert v1_version == 1
        conn.executescript(v1_script)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (1, '2026-12-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO tasks (id, name, target, base_done, active, created_at) VALUES ('t1', 'legacy_task', 10, 1, 1, '2026-12-01T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()

    store = AppStore(db_path, seed_demo_tasks=False)
    try:
        assert [t["name"] for t in store.list_tasks()] == ["legacy_task"]
    finally:
        store.close()

    # Re-opening must be idempotent and keep versions {1, 2} with all v2 indexes present.
    store2 = AppStore(db_path, seed_demo_tasks=False)
    try:
        check = sqlite3.connect(str(db_path))
        try:
            versions = {row[0] for row in check.execute("SELECT version FROM schema_migrations").fetchall()}
            indexes = {
                row[0]
                for row in check.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
            }
        finally:
            check.close()
        assert versions == {1, 2}
        expected_indexes = {
            "idx_segments_batch_seq",
            "idx_acceptances_session_rev",
            "idx_marks_session_id",
            "idx_batches_state_started",
            "idx_batches_task_trial_state",
            "idx_segment_events_session",
        }
        assert expected_indexes.issubset(indexes)
    finally:
        store2.close()



def test_database_rejects_newer_schema_version(tmp_path: Path) -> None:
    db_path = tmp_path / "future.db"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (max(version for version, _ in MIGRATIONS) + 1, "2026-12-11T00:00:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(RuntimeError, match="newer than this application supports"):
        AppStore(db_path, seed_demo_tasks=False)


def test_append_acceptance_concurrent_revisions_are_unique(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "concurrent.db", seed_demo_tasks=False)
    try:
        store.save_batch(
            {
                "id": "b1",
                "name": "batch-1",
                "task_id": None,
                "task": None,
                "trial": True,
                "device": "pnlink",
                "target": None,
                "wearer": "",
                "meta": {},
                "state": "open",
                "started_at": "2026-12-08T05:00:00Z",
                "ended_at": None,
            }
        )
        store.save_segment(
            {
                "session_id": "seg_concurrent",
                "batch_id": "b1",
                "seq": 1,
                "trial": True,
                "origin": "page",
                "result": "saved",
                "counts_final": True,
                "missing_topics": [],
                "duration_s": 4.0,
                "status": "accepted",
            }
        )

        def _append(idx: int) -> int:
            return store.append_acceptance(
                "seg_concurrent",
                outcome="成功",
                wearer=f"user-{idx}",
                tags=[],
                notes=f"rev-{idx}",
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            revs = list(pool.map(_append, range(16)))
        assert sorted(revs) == list(range(1, 17))
    finally:
        store.close()
