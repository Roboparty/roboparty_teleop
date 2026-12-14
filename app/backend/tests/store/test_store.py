"""AppStore on SQLite WAL: append-only acceptances, rollups, and the ordered write buffer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import logging
from pathlib import Path
import sqlite3

import pytest

from rp_app.store.database import AppStore
from rp_app.store.sqlite import SQLiteEngine
from support.store import batch_row, failing_inserts, segment_row


def test_store_wal_append_only_and_task_rollup(store: AppStore) -> None:
    store.upsert_task("t1", "pick_cup", 10, base_done=2)
    store.save_batch(batch_row(
        name="20261208-下午", task_id="t1", task="pick_cup", trial=False, target=5, wearer="张三",
        state="closed", ended_at="2026-12-08T06:00:00Z",
    ))
    store.save_segment(segment_row("20261208_140000_aaaaaaaa", duration_s=12.0, status="accepted"))
    store.save_segment(segment_row("20261208_140100_bbbbbbbb", seq=2, trial=False, duration_s=8.5))
    r1 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="成功", wearer="张三", tags=["抖动"], notes="第一次")
    r2 = store.append_acceptance("20261208_140000_aaaaaaaa", outcome="失败", wearer="张三", tags=[], notes="修订")
    assert (r1, r2) == (1, 2)

    assert store.list_tasks()[0]["done"] == 3  # base_done(2) + accepted(1)
    segs = store.list_batch_segments("b1")
    assert len(segs) == 2
    assert segs[0]["completion"] == "失败"
    assert segs[0]["notes"] == "修订"
    assert segs[1]["completion"] is None
    assert segs[1]["wearer"] == ""
    assert segs[1]["tags"] == []


def test_write_buffer_preserves_strict_fifo_and_recovers(tmp_path: Path, store: AppStore) -> None:
    with failing_inserts(tmp_path / "app.db", "settings", when="NEW.key = 'k1'"):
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

    # Fault cleared; the next write automatically flushes buffered writes in strict FIFO order.
    store.set_setting("k3", "fourth")
    assert store.write_degraded is False
    assert store.last_write_error == ""
    assert store.pending_write_count == 0
    assert store.get_setting("k1") == "third"
    assert store.get_setting("k2") == "second"
    assert store.get_setting("k3") == "fourth"


def test_write_buffer_overflow_preserves_queued_writes_and_reports_rejected_group(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    db_path = tmp_path / "overflow.db"
    engine = SQLiteEngine(db_path, max_pending_writes=2)
    try:
        with failing_inserts(db_path, "settings"), caplog.at_level(logging.ERROR, logger="rp_app.store.sqlite"):
            for value in ("first", "second", "rejected"):
                assert engine.execute_write(
                    "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                    (value, '"value"', "now"),
                ) is False

        assert engine.pending_write_count == 2
        assert engine.write_buffer_overflow_count == 1
        assert "rejected 1 write group" in engine.last_write_error
        assert any("write buffer full" in rec.message for rec in caplog.records)

        assert engine.flush_buffered_writes() == 2
        assert engine.pending_write_count == 0
        assert engine.write_buffer_overflow_count == 1
        with closing(sqlite3.connect(str(db_path))) as admin:
            assert [row[0] for row in admin.execute("SELECT key FROM settings ORDER BY rowid")] == ["first", "second"]
    finally:
        engine.close()


def test_replace_segment_marks_is_atomic(tmp_path: Path, store: AppStore) -> None:
    store.save_batch(batch_row())
    store.save_segment(segment_row("seg_1"))
    store.replace_segment_marks("seg_1", [
        {"tag": "orig_a", "note": "a", "elapsed_s": 1.0, "wall_time": "2026-12-08T05:00:01Z"},
        {"tag": "orig_b", "note": "b", "elapsed_s": 2.0, "wall_time": "2026-12-08T05:00:02Z"},
    ])
    assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["orig_a", "orig_b"]

    with failing_inserts(tmp_path / "app.db", "marks", when="NEW.tag = 'bad_mark'"):
        # Second INSERT fails -> entire DELETE + INSERTs transaction must roll back intact.
        store.replace_segment_marks("seg_1", [
            {"tag": "new_ok", "note": "", "elapsed_s": 3.0, "wall_time": "2026-12-08T05:00:03Z"},
            {"tag": "bad_mark", "note": "", "elapsed_s": 4.0, "wall_time": "2026-12-08T05:00:04Z"},
        ])
        assert store.write_degraded is True
        assert store.pending_write_count == 1
        assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["orig_a", "orig_b"]

    # Once recovered, flushing replays the entire replacement atomically.
    assert store.flush_buffered_writes() == 1
    assert store.write_degraded is False
    assert [m["tag"] for m in store.list_segment_marks("seg_1")] == ["new_ok", "bad_mark"]


def test_append_acceptance_concurrent_revisions_are_unique(store: AppStore) -> None:
    store.save_batch(batch_row())
    store.save_segment(segment_row("seg_concurrent", duration_s=4.0, status="accepted"))

    def append(idx: int) -> int:
        return store.append_acceptance("seg_concurrent", outcome="成功", wearer=f"user-{idx}", tags=[], notes=f"rev-{idx}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        revs = list(pool.map(append, range(16)))
    assert sorted(revs) == list(range(1, 17))


def test_failing_inserts_cleans_up_after_context_exception(tmp_path: Path, store: AppStore) -> None:
    with pytest.raises(ValueError, match="simulated context failure"):
        with failing_inserts(tmp_path / "app.db", "settings"):
            store.set_setting("during_fault", "buffered")
            assert store.write_degraded is True
            assert store.pending_write_count == 1
            raise ValueError("simulated context failure")

    store.set_setting("after_fault", "persisted")
    assert store.write_degraded is False
    assert store.pending_write_count == 0
    assert store.get_setting("during_fault") == "buffered"
    assert store.get_setting("after_fault") == "persisted"
