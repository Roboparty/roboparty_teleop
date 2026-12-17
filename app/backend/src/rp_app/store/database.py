"""B10 SQLite (WAL) business metadata store."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from .records import DataRecords
from .schema import DEFAULT_DEMO_TASKS
from .sqlite import SQLiteEngine, Statement, utc_now_iso


class AppStore:
    """Thread-safe SQLite (WAL) store for business metadata, settings, and acks."""

    def __init__(self, db_path: Path, *, seed_demo_tasks: bool = False) -> None:
        self.db_path = Path(db_path)
        self._db = SQLiteEngine(self.db_path)
        self.records = DataRecords(self._db)
        if seed_demo_tasks:
            self.seed_tasks_if_empty(DEFAULT_DEMO_TASKS)

    @property
    def write_degraded(self) -> bool:
        return self._db.write_degraded

    @property
    def last_write_error(self) -> str:
        return self._db.last_write_error

    @property
    def pending_write_count(self) -> int:
        return self._db.pending_write_count

    @property
    def write_buffer_overflow_count(self) -> int:
        return self._db.write_buffer_overflow_count

    def flush_buffered_writes(self) -> int:
        return self._db.flush_buffered_writes()

    def close(self) -> None:
        self._db.close()

    # -- tasks ------------------------------------------------------------------

    def seed_tasks_if_empty(self, tasks: tuple[dict[str, Any], ...]) -> None:
        with self._db.lock:
            row = self._db.fetchone("SELECT COUNT(*) FROM tasks")
            if row is not None and int(row[0]) > 0:
                return
            now = utc_now_iso()
            statements: list[Statement] = [
                (
                    "INSERT OR IGNORE INTO tasks (id, name, target, base_done, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (task["id"], task["name"], int(task["target"]), int(task.get("base_done", 0)), now),
                )
                for task in tasks
            ]
            self._db.execute_writes(statements)

    def upsert_task(self, task_id: str, name: str, target: int, base_done: int = 0) -> None:
        self._db.execute_write(
            """
            INSERT INTO tasks (id, name, target, base_done, active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, target=excluded.target, active=1
            """,
            (task_id, name, int(target), int(base_done), utc_now_iso()),
        )

    def list_tasks(self) -> list[dict[str, Any]]:
        rows = self._db.fetchall(
            """
            SELECT t.id, t.name, t.target, t.base_done,
                   COALESCE(SUM(CASE WHEN b.state = 'closed' AND s.origin != 'external'
                                     AND s.status IN ('accepted', 'deferred') THEN 1 ELSE 0 END), 0) AS settled_done
            FROM tasks t
            LEFT JOIN batches b ON b.task_id = t.id AND b.trial = 0
            LEFT JOIN segments s ON s.batch_id = b.id
            WHERE t.active = 1
            GROUP BY t.id
            ORDER BY t.created_at ASC, t.id ASC
            """
        )
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "target": int(row["target"]),
                "done": int(row["base_done"]) + int(row["settled_done"]),
            }
            for row in rows
        ]

    # -- batches ----------------------------------------------------------------

    def save_batch(self, batch: dict[str, Any]) -> None:
        self._db.execute_write(
            """
            INSERT INTO batches (id, name, task_id, task_name, trial, device, target_count, wearer, meta_json, state, started_at, ended_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                task_id=excluded.task_id,
                task_name=excluded.task_name,
                trial=excluded.trial,
                device=excluded.device,
                target_count=excluded.target_count,
                wearer=excluded.wearer,
                meta_json=excluded.meta_json,
                state=excluded.state,
                ended_at=excluded.ended_at
            """,
            (
                batch["id"],
                batch["name"],
                batch.get("task_id"),
                batch.get("task"),
                1 if batch.get("trial") else 0,
                batch.get("device"),
                batch.get("target"),
                batch.get("wearer", ""),
                json.dumps(batch.get("meta") or {}, ensure_ascii=False),
                batch["state"],
                batch.get("started_at") or utc_now_iso(),
                batch.get("ended_at"),
            ),
        )

    def get_active_batch(self) -> dict[str, Any] | None:
        with self._db.lock:
            row = self._db.fetchone(
                "SELECT * FROM batches WHERE state IN ('draft', 'open', 'ending') ORDER BY started_at DESC LIMIT 1"
            )
            if row is None:
                return None
            return self._row_to_batch(row)

    def get_latest_closed_batch(self) -> dict[str, Any] | None:
        with self._db.lock:
            row = self._db.fetchone(
                "SELECT * FROM batches WHERE state = 'closed' AND id != 'imported' ORDER BY ended_at DESC, started_at DESC LIMIT 1"
            )
            if row is None:
                return None
            return self._row_to_batch(row)

    def _row_to_batch(self, row: sqlite3.Row) -> dict[str, Any]:
        segs = self.list_batch_segments(row["id"])
        return {
            "id": row["id"],
            "name": row["name"],
            "task_id": row["task_id"],
            "task": row["task_name"],
            "trial": bool(row["trial"]),
            "device": row["device"],
            "target": row["target_count"],
            "wearer": row["wearer"],
            "meta": json.loads(row["meta_json"] or "{}"),
            "state": row["state"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "segments": segs,
        }

    # -- runs & segments --------------------------------------------------------

    def record_run_start(self, run_id: str, device: str, config_hash: str, args: list[str]) -> None:
        self._db.execute_write(
            "INSERT OR REPLACE INTO runs (run_id, device, config_hash, args_json, started_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, device, config_hash, json.dumps(args, ensure_ascii=False), utc_now_iso()),
        )

    def record_run_end(self, run_id: str) -> None:
        self._db.execute_write(
            "UPDATE runs SET ended_at = ? WHERE run_id = ?",
            (utc_now_iso(), run_id),
        )

    def save_segment(self, segment: dict[str, Any], *, insert_only: bool = False) -> None:
        insert = """
            INSERT INTO segments (
                session_id, request_id, batch_id, run_id, seq, trial, origin,
                result, counts_final, missing_topics_json, duration_s, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        update = """
            ON CONFLICT(session_id) DO UPDATE SET
                status=excluded.status,
                result=excluded.result,
                counts_final=excluded.counts_final,
                missing_topics_json=excluded.missing_topics_json,
                duration_s=excluded.duration_s
        """
        self._db.execute_write(
            insert + ("ON CONFLICT(session_id) DO NOTHING" if insert_only else update),
            (
                segment["session_id"],
                segment.get("request_id", ""),
                segment["batch_id"],
                segment.get("run_id"),
                int(segment["seq"]),
                1 if segment.get("trial") else 0,
                segment.get("origin", "page"),
                segment.get("result", "saved"),
                1 if segment.get("counts_final", True) else 0,
                json.dumps(segment.get("missing_topics") or [], ensure_ascii=False),
                float(segment.get("duration_s", 0.0)),
                segment["status"],
                segment.get("created_at") or utc_now_iso(),
            ),
        )

    def append_acceptance(
        self,
        session_id: str,
        *,
        outcome: str | None,
        wearer: str,
        tags: list[str],
        notes: str,
    ) -> int:
        with self._db.lock:
            row = self._db.fetchone(
                "SELECT COALESCE(MAX(revision), 0) FROM acceptances WHERE session_id = ?",
                (session_id,),
            )
            revision = (int(row[0]) if row is not None else 0) + 1
            self._db.execute_write(
                """
                INSERT INTO acceptances (session_id, revision, outcome, wearer, tags_json, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, revision, outcome, wearer, json.dumps(tags, ensure_ascii=False), notes, utc_now_iso()),
            )
            return revision

    def replace_segment_marks(self, session_id: str, marks: list[dict[str, Any]]) -> None:
        statements: list[Statement] = [
            ("DELETE FROM marks WHERE session_id = ?", (session_id,)),
        ]
        for mark in marks:
            statements.append(
                (
                    "INSERT INTO marks (session_id, tag, note, elapsed_s, wall_time) VALUES (?, ?, ?, ?, ?)",
                    (
                        session_id,
                        str(mark["tag"]),
                        str(mark.get("note", "")),
                        float(mark.get("elapsed_s", 0.0)),
                        str(mark.get("wall_time") or utc_now_iso()),
                    ),
                )
            )
        self._db.execute_writes(statements)

    def append_segment_event(self, session_id: str, kind: str, detail: dict[str, Any] | None = None) -> None:
        self._db.execute_write(
            "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (session_id, kind, json.dumps(detail or {}, ensure_ascii=False), utc_now_iso()),
        )

    def list_batch_segments(self, batch_id: str) -> list[dict[str, Any]]:
        rows = self._db.fetchall(
            """
            WITH latest_acceptances AS (
                SELECT
                    session_id,
                    outcome,
                    wearer,
                    notes,
                    tags_json,
                    ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY revision DESC, id DESC) AS rn
                FROM acceptances
                WHERE session_id IN (SELECT session_id FROM segments WHERE batch_id = ?)
            )
            SELECT
                s.*,
                la.outcome AS latest_outcome,
                la.wearer AS latest_wearer,
                la.notes AS latest_notes,
                la.tags_json AS latest_tags
            FROM segments s
            LEFT JOIN latest_acceptances la
                ON la.session_id = s.session_id AND la.rn = 1
            WHERE s.batch_id = ?
            ORDER BY s.seq ASC, s.created_at ASC
            """,
            (batch_id, batch_id),
        )
        return [
            {
                "session_id": row["session_id"],
                "seq": int(row["seq"]),
                "trial": bool(row["trial"]),
                "origin": row["origin"],
                "result": row["result"],
                "counts_final": bool(row["counts_final"]),
                "missing_topics": json.loads(row["missing_topics_json"] or "[]"),
                "duration_s": float(row["duration_s"]),
                "status": row["status"],
                "completion": row["latest_outcome"],
                "wearer": row["latest_wearer"] or "",
                "notes": row["latest_notes"] or "",
                "tags": json.loads(row["latest_tags"] or "[]"),
            }
            for row in rows
        ]

    def list_segment_marks(self, session_id: str) -> list[dict[str, Any]]:
        rows = self._db.fetchall(
            "SELECT tag, note, elapsed_s, wall_time FROM marks WHERE session_id = ? ORDER BY id",
            (session_id,),
        )
        return [dict(row) for row in rows]

    def has_segment(self, session_id: str) -> bool:
        return self._db.fetchone("SELECT 1 FROM segments WHERE session_id = ?", (session_id,)) is not None

    def count_todo_segments(self) -> tuple[int, int]:
        """Return (saved_segments_count, deferred_segments_count) across all batches."""
        row = self._db.fetchone(
            """
            SELECT
                COALESCE(SUM(CASE WHEN result = 'saved' THEN 1 ELSE 0 END), 0) AS saved_cnt,
                COALESCE(SUM(CASE WHEN status = 'deferred' THEN 1 ELSE 0 END), 0) AS deferred_cnt
            FROM segments
            """
        )
        if row is None:
            return 0, 0
        return int(row["saved_cnt"]), int(row["deferred_cnt"])

    # -- acks & wizard ----------------------------------------------------------

    def set_ack(
        self,
        item: str,
        *,
        checked: bool,
        batch_id: str | None = None,
        valid_until: str | None = None,
    ) -> None:
        self._db.execute_write(
            """
            INSERT INTO acks (item, batch_id, checked, valid_until, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(item) DO UPDATE SET
                batch_id=excluded.batch_id,
                checked=excluded.checked,
                valid_until=excluded.valid_until,
                updated_at=excluded.updated_at
            """,
            (item, batch_id, 1 if checked else 0, valid_until, utc_now_iso()),
        )

    def get_acks(self) -> dict[str, dict[str, Any]]:
        rows = self._db.fetchall("SELECT * FROM acks")
        return {
            row["item"]: {
                "checked": bool(row["checked"]),
                "batch_id": row["batch_id"],
                "valid_until": row["valid_until"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        }

    def save_wizard(self, batch_id: str, wizard: dict[str, Any] | None) -> None:
        if wizard is None:
            self._db.execute_write("DELETE FROM wizard_state WHERE batch_id = ?", (batch_id,))
            return
        self._db.execute_write(
            """
            INSERT INTO wizard_state (batch_id, robot_supported, exited, board_closed, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(batch_id) DO UPDATE SET
                robot_supported=excluded.robot_supported,
                exited=excluded.exited,
                board_closed=excluded.board_closed,
                updated_at=excluded.updated_at
            """,
            (
                batch_id,
                1 if wizard.get("robot_supported") else 0,
                1 if wizard.get("exited") else 0,
                1 if wizard.get("board_closed") else 0,
                utc_now_iso(),
            ),
        )

    def get_wizard(self, batch_id: str) -> dict[str, Any] | None:
        row = self._db.fetchone("SELECT * FROM wizard_state WHERE batch_id = ?", (batch_id,))
        if row is None:
            return None
        return {
            "robot_supported": bool(row["robot_supported"]),
            "exited": bool(row["exited"]),
            "board_closed": bool(row["board_closed"]),
        }

    # -- settings ---------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._db.fetchone("SELECT value_json FROM settings WHERE key = ?", (key,))
        if row is None:
            return default
        return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        self._db.execute_write(
            """
            INSERT INTO settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
        )

    # -- auth sessions & account seats -------------------------------------------

    def insert_auth_session(self, record: dict[str, Any]) -> bool:
        """Persist a newly issued login session; False means it was NOT stored (caller must not issue it)."""
        return self._db.try_writes(
            (
                (
                    """
                    INSERT INTO auth_sessions (session_id, token_hash, account, display_name, created_at,
                                               expires_at, revoked_at, revoked_reason, client_ip, agent, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)
                    """,
                    (
                        record["session_id"],
                        record["token_hash"],
                        record["account"],
                        record["display_name"],
                        record["created_at"],
                        record["expires_at"],
                        record.get("client_ip", ""),
                        record.get("agent", ""),
                        record["last_seen_at"],
                    ),
                ),
            )
        )

    def revoke_auth_session(self, session_id: str, *, revoked_at: str, reason: str) -> None:
        self._db.execute_write(
            "UPDATE auth_sessions SET revoked_at = ?, revoked_reason = ? WHERE session_id = ? AND revoked_at IS NULL",
            (revoked_at, reason, session_id),
        )

    def touch_auth_session(self, session_id: str, last_seen_at: str) -> None:
        self._db.execute_write(
            "UPDATE auth_sessions SET last_seen_at = ? WHERE session_id = ?",
            (last_seen_at, session_id),
        )

    def list_auth_sessions(self) -> list[dict[str, Any]]:
        rows = self._db.fetchall("SELECT * FROM auth_sessions ORDER BY created_at ASC, session_id ASC")
        return [dict(row) for row in rows]

    def purge_auth_sessions(self, before_iso: str) -> None:
        """Delete sessions that expired or were revoked before ``before_iso``."""
        self._db.execute_write(
            "DELETE FROM auth_sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)",
            (before_iso, before_iso),
        )

    def save_auth_seat(
        self,
        account: str,
        *,
        session_id: str | None,
        last_holder: str | None,
        release_reason: str | None,
        grace_expires_at: str | None = None,
    ) -> None:
        self._db.execute_write(
            """
            INSERT INTO auth_seats (account, session_id, last_holder, release_reason, updated_at, grace_expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(account) DO UPDATE SET
                session_id=excluded.session_id,
                last_holder=excluded.last_holder,
                release_reason=excluded.release_reason,
                updated_at=excluded.updated_at,
                grace_expires_at=excluded.grace_expires_at
            """,
            (account, session_id, last_holder, release_reason, utc_now_iso(), grace_expires_at),
        )

    def list_auth_seats(self) -> list[dict[str, Any]]:
        rows = self._db.fetchall("SELECT account, session_id, last_holder, release_reason, grace_expires_at FROM auth_seats")
        return [dict(row) for row in rows]
