"""SQLite schema definitions, versioned migrations, and default seed data for B10."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import sqlite3
from typing import Any


MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            target INTEGER NOT NULL,
            base_done INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS batches (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            task_id TEXT,
            task_name TEXT,
            trial INTEGER NOT NULL DEFAULT 0,
            device TEXT,
            target_count INTEGER,
            wearer TEXT NOT NULL DEFAULT '',
            meta_json TEXT NOT NULL DEFAULT '{}',
            state TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT
        );

        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            device TEXT NOT NULL,
            config_hash TEXT NOT NULL,
            args_json TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT
        );

        CREATE TABLE IF NOT EXISTS segments (
            session_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL DEFAULT '',
            batch_id TEXT NOT NULL,
            run_id TEXT,
            seq INTEGER NOT NULL,
            trial INTEGER NOT NULL DEFAULT 0,
            origin TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT 'saved',
            counts_final INTEGER NOT NULL DEFAULT 1,
            missing_topics_json TEXT NOT NULL DEFAULT '[]',
            duration_s REAL NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        );

        CREATE TABLE IF NOT EXISTS acceptances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            outcome TEXT,
            wearer TEXT NOT NULL,
            tags_json TEXT NOT NULL DEFAULT '[]',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES segments(session_id)
        );

        CREATE TABLE IF NOT EXISTS marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            tag TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            elapsed_s REAL NOT NULL,
            wall_time TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES segments(session_id)
        );

        CREATE TABLE IF NOT EXISTS acks (
            item TEXT PRIMARY KEY,
            batch_id TEXT,
            checked INTEGER NOT NULL DEFAULT 0,
            valid_until TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS segment_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS wizard_state (
            batch_id TEXT PRIMARY KEY,
            robot_supported INTEGER NOT NULL DEFAULT 0,
            exited INTEGER NOT NULL DEFAULT 0,
            board_closed INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        );
        """,
    ),
    (
        2,
        """
        CREATE INDEX IF NOT EXISTS idx_segments_batch_seq
            ON segments(batch_id, seq, created_at);

        CREATE INDEX IF NOT EXISTS idx_acceptances_session_rev
            ON acceptances(session_id, revision DESC);

        CREATE INDEX IF NOT EXISTS idx_marks_session_id
            ON marks(session_id, id);

        CREATE INDEX IF NOT EXISTS idx_batches_state_started
            ON batches(state, started_at DESC);

        CREATE INDEX IF NOT EXISTS idx_batches_task_trial_state
            ON batches(task_id, trial, state);

        CREATE INDEX IF NOT EXISTS idx_segment_events_session
            ON segment_events(session_id);
        """,
    ),
    (
        3,
        # B11 tasks: platform task mirror + report outbox (backend/docs/tasks.md §9).
        # Legacy rows stay `source='local'`; `base_done` is kept (dropping a column rebuilds the table).
        """
        ALTER TABLE tasks ADD COLUMN source TEXT NOT NULL DEFAULT 'local';
        ALTER TABLE tasks ADD COLUMN platform_task_id TEXT;
        ALTER TABLE tasks ADD COLUMN remote_revision INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE tasks ADD COLUMN account_id TEXT;
        ALTER TABLE tasks ADD COLUMN assigned INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE tasks ADD COLUMN title TEXT;
        ALTER TABLE tasks ADD COLUMN status TEXT NOT NULL DEFAULT 'active';
        ALTER TABLE tasks ADD COLUMN platform_done INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal';
        ALTER TABLE tasks ADD COLUMN due_date TEXT;
        ALTER TABLE tasks ADD COLUMN requirements_json TEXT NOT NULL DEFAULT '{}';
        ALTER TABLE tasks ADD COLUMN instruction TEXT NOT NULL DEFAULT '';
        ALTER TABLE tasks ADD COLUMN references_json TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE tasks ADD COLUMN note TEXT NOT NULL DEFAULT '';
        ALTER TABLE tasks ADD COLUMN assigned_by TEXT;
        ALTER TABLE tasks ADD COLUMN assigned_at TEXT;
        ALTER TABLE tasks ADD COLUMN completed_at TEXT;
        ALTER TABLE tasks ADD COLUMN remote_updated_at TEXT;
        ALTER TABLE tasks ADD COLUMN synced_at TEXT;

        UPDATE tasks SET platform_done = base_done, title = name WHERE source = 'local';

        CREATE TABLE IF NOT EXISTS task_reports (
            report_id       TEXT PRIMARY KEY,
            kind            TEXT NOT NULL DEFAULT 'batch',
            task_id         TEXT NOT NULL,
            batch_id        TEXT NOT NULL,
            account_id      TEXT NOT NULL,
            valid_count     INTEGER NOT NULL,
            payload_json    TEXT NOT NULL,
            state           TEXT NOT NULL,
            attempts        INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TEXT,
            last_error      TEXT,
            reject_code     TEXT,
            created_at      TEXT NOT NULL,
            acked_at        TEXT,
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_task_reports_batch ON task_reports(batch_id, kind);
        CREATE INDEX IF NOT EXISTS idx_task_reports_state ON task_reports(state, next_attempt_at);
        CREATE INDEX IF NOT EXISTS idx_tasks_account ON tasks(account_id, assigned, status);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_platform_identity
            ON tasks(account_id, platform_task_id) WHERE source = 'platform';
        """,
    ),
)

DEFAULT_DEMO_TASKS: tuple[dict[str, Any], ...] = (
    {"id": "t_pick_cup", "name": "pick_cup", "target": 60, "base_done": 24},
    {"id": "t_fold_towel", "name": "fold_towel", "target": 40, "base_done": 15},
    {"id": "t_pour_water", "name": "pour_water", "target": 30, "base_done": 3},
)


def _default_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply_migrations(
    conn: sqlite3.Connection,
    *,
    now_fn: Callable[[], str] = _default_now_iso,
) -> None:
    """Apply pending schema migrations in version order."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    latest_supported = max((version for version, _ in MIGRATIONS), default=0)
    if applied and max(applied) > latest_supported:
        raise RuntimeError(
            f"Database schema version {max(applied)} is newer than this application supports "
            f"(latest supported: {latest_supported})"
        )
    unsupported = applied - {version for version, _ in MIGRATIONS}
    if unsupported:
        raise RuntimeError(
            f"Database contains unsupported schema version(s): {sorted(unsupported)} "
            f"(latest supported: {latest_supported})"
        )
    for version, script in MIGRATIONS:
        if version in applied:
            continue
        conn.executescript(script)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, now_fn()),
        )
        conn.commit()
