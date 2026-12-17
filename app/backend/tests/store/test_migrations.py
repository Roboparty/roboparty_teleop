"""Schema migrations: legacy upgrade idempotency and refusal of newer schemas."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from rp_app.store.database import AppStore
from rp_app.store.schema import MIGRATIONS


def test_migration_v1_upgrade_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    with closing(sqlite3.connect(str(db_path))) as conn:
        v1_version, v1_script = MIGRATIONS[0]
        assert v1_version == 1
        conn.executescript(v1_script)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (1, '2026-12-01T00:00:00+00:00')")
        conn.execute(
            "INSERT INTO tasks (id, name, target, base_done, active, created_at) "
            "VALUES ('t1', 'legacy_task', 10, 1, 1, '2026-12-01T00:00:00+00:00')"
        )
        conn.commit()

    # Opening twice must be idempotent, apply every later version once and keep all indexes present.
    for _ in range(2):
        store = AppStore(db_path, seed_demo_tasks=False)
        try:
            assert [t["name"] for t in store.list_tasks()] == ["legacy_task"]
        finally:
            store.close()

    with closing(sqlite3.connect(str(db_path))) as check:
        versions = {row[0] for row in check.execute("SELECT version FROM schema_migrations")}
        indexes = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert versions == {version for version, _ in MIGRATIONS}
    assert {"auth_sessions", "auth_seats"} <= tables
    assert "idx_auth_sessions_account" in indexes
    assert {"qc_records", "archive_marks", "derived_sessions", "redo_requests", "jobs", "job_items"} <= tables
    assert "task_reports" in tables
    assert {
        "idx_segments_batch_seq",
        "idx_acceptances_session_rev",
        "idx_marks_session_id",
        "idx_batches_state_started",
        "idx_batches_task_trial_state",
        "idx_segment_events_session",
        "idx_qc_records_session_rev",
        "idx_derived_source",
        "idx_redo_requests_batch",
        "idx_job_items_job",
        "idx_job_items_session",
        "idx_jobs_state",
    } <= indexes


def test_database_rejects_newer_schema_version(tmp_path: Path) -> None:
    db_path = tmp_path / "future.db"
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (max(version for version, _ in MIGRATIONS) + 1, "2026-12-11T00:00:00+00:00"),
        )
        conn.commit()

    with pytest.raises(RuntimeError, match="newer than this application supports"):
        AppStore(db_path, seed_demo_tasks=False)


def test_migration_v3_adds_data_tables_and_one_imported_batch(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    for _ in range(2):
        AppStore(db_path, seed_demo_tasks=False).close()
    with closing(sqlite3.connect(str(db_path))) as check:
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        imported = check.execute("SELECT name, state FROM batches WHERE id = 'imported'").fetchall()
    assert {"qc_records", "archive_marks", "derived_sessions", "redo_requests", "jobs", "job_items"} <= tables
    assert imported == [("无记录单 (导入)", "closed")]


def test_imported_batch_is_not_offered_as_the_old_batch(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "app.db", seed_demo_tasks=False)
    try:
        assert store.get_latest_closed_batch() is None
    finally:
        store.close()
