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
        """
        CREATE TABLE IF NOT EXISTS auth_sessions (
            session_id     TEXT PRIMARY KEY,
            token_hash     TEXT NOT NULL UNIQUE,
            account        TEXT NOT NULL,
            display_name   TEXT NOT NULL,
            created_at     TEXT NOT NULL,
            expires_at     TEXT NOT NULL,
            revoked_at     TEXT,
            revoked_reason TEXT,
            client_ip      TEXT NOT NULL DEFAULT '',
            agent          TEXT NOT NULL DEFAULT '',
            last_seen_at   TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_auth_sessions_account ON auth_sessions(account);

        CREATE TABLE IF NOT EXISTS auth_seats (
            account        TEXT PRIMARY KEY,
            session_id     TEXT,
            last_holder    TEXT,
            release_reason TEXT,
            updated_at     TEXT NOT NULL
        );
        """,
    ),
    (
        4,
        "ALTER TABLE auth_seats ADD COLUMN grace_expires_at TEXT;",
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
