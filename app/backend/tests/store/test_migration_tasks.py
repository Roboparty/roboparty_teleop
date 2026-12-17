"""Tasks migration v6 (tasks.md §9.3): legacy tasks stay local, keep their totals, and never merge with platform rows."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

from rp_app.store.database import AppStore
from rp_app.store.schema import MIGRATIONS, TASKS_MIGRATION
from support.tasks import Harness


def _legacy_v2_db(path: Path) -> None:
    with closing(sqlite3.connect(str(path))) as conn:
        for version, script in MIGRATIONS[:2]:
            conn.executescript(script)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, '2026-12-01T00:00:00+00:00')", (version,))
        conn.execute(
            "INSERT INTO tasks (id, name, target, base_done, active, created_at) "
            "VALUES ('t_pick_cup', 'pick_cup', 60, 24, 1, '2026-12-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO tasks (id, name, target, base_done, active, created_at) "
            "VALUES ('t_old', 'old_task', 10, 0, 0, '2026-12-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO batches (id, name, task_id, task_name, trial, state, started_at, ended_at) "
            "VALUES ('b_legacy', '升级前批次', 't_pick_cup', 'pick_cup', 0, 'closed', '2026-12-10T01:00:00Z', '2026-12-10T03:00:00Z')"
        )
        for i in range(4):
            conn.execute(
                "INSERT INTO segments (session_id, batch_id, seq, origin, status, created_at) "
                "VALUES (?, 'b_legacy', ?, 'page', 'accepted', '2026-12-10T02:00:00Z')",
                (f"s{i}", i + 1),
            )
        conn.commit()


def test_v2_upgrade_keeps_local_identity_and_total(tmp_path: Path) -> None:
    db = tmp_path / "app.db"
    _legacy_v2_db(db)
    store = AppStore(db)
    try:
        rows = {r["id"]: r for r in store.task_progress_rows(None)}
        assert list(rows) == ["t_pick_cup"]  # inactive legacy tasks stay hidden
        row = rows["t_pick_cup"]
        assert (row["source"], row["title"], row["platform_done"], row["pending"]) == ("local", "pick_cup", 24, 4)
        assert store.list_tasks() == [{"id": "t_pick_cup", "name": "pick_cup", "target": 60, "done": 28}]
    finally:
        store.close()
    with closing(sqlite3.connect(str(db))) as check:
        assert {r[0] for r in check.execute("SELECT version FROM schema_migrations")} == {v for v, _ in MIGRATIONS}
        assert check.execute("SELECT COUNT(*) FROM task_reports").fetchone()[0] == 0


async def test_first_platform_sync_after_upgrade_keeps_28_and_separate_rows(tmp_path: Path) -> None:
    _legacy_v2_db(tmp_path / "app.db")
    h = Harness(tmp_path)
    try:
        await h.sync()
        cards = [c for c in h.service.list_view().items if c.code == "pick_cup"]
        local = next(c for c in cards if c.source == "local")
        platform = next(c for c in cards if c.source == "platform")
        assert local.id == "t_pick_cup" and local.progress.settled == 28
        assert platform.id != "t_pick_cup" and platform.progress.settled == 24
        detail = h.service.detail_view("t_pick_cup", is_operator=True)
        assert detail is not None
        assert detail.progress_labels.platform == "本地累计" and detail.progress_labels.pending == "本机已结算"
        assert [b.report.label for b in detail.batches] == ["本地任务, 无需上报"]
        assert not detail.batches[0].retry_enabled
        summary = h.service.summary_view(mode="ready", operator_holder=None)
        assert summary.counts.pending_reports == 0  # legacy batches are never reported
        assert h.store.unresolved_reports(h.service.session.account_id or "") == []
    finally:
        h.close()


def test_new_database_is_created_with_tasks_migration_and_no_task_seed(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "fresh.db")
    try:
        assert store.task_progress_rows("anyone") == []
    finally:
        store.close()
    with closing(sqlite3.connect(str(tmp_path / "fresh.db"))) as check:
        indexes = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_task_reports_batch", "idx_task_reports_state", "idx_tasks_account", "idx_tasks_platform_identity"} <= indexes


def test_database_from_the_pre_merge_task_branch_gets_auth_and_data(tmp_path: Path) -> None:
    """That branch stored the task migration as v3 (now auth); the store must still add auth and data."""
    db = tmp_path / "app.db"
    _legacy_v2_db(db)
    tasks_sql = dict(MIGRATIONS)[TASKS_MIGRATION]
    with closing(sqlite3.connect(str(db))) as conn:
        conn.executescript(tasks_sql)
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (3, '2026-12-15T00:00:00+00:00')")
        conn.commit()
    store = AppStore(db)
    try:
        assert store.list_tasks() == [{"id": "t_pick_cup", "name": "pick_cup", "target": 60, "done": 28}]
    finally:
        store.close()
    with closing(sqlite3.connect(str(db))) as check:
        versions = {r[0] for r in check.execute("SELECT version FROM schema_migrations")}
        tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert versions == {v for v, _ in MIGRATIONS}
    assert {"auth_sessions", "auth_seats", "qc_records", "task_reports"} <= tables
