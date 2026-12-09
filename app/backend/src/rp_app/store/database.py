"""B10 SQLite (WAL) persistence with versioned migrations and write-failure buffer."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
)

DEFAULT_DEMO_TASKS: tuple[dict[str, Any], ...] = (
    {"id": "t_pick_cup", "name": "pick_cup", "target": 60, "base_done": 24},
    {"id": "t_fold_towel", "name": "fold_towel", "target": 40, "base_done": 15},
    {"id": "t_pour_water", "name": "pour_water", "target": 30, "base_done": 3},
)


@dataclass
class BufferedWrite:
    sql: str
    params: tuple[Any, ...]


class AppStore:
    """Thread-safe SQLite (WAL) store for business metadata, settings, and acks."""

    def __init__(self, db_path: Path, *, seed_demo_tasks: bool = False) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pending_writes: deque[BufferedWrite] = deque(maxlen=512)
        self.write_degraded = False
        self.last_write_error = ""
        self._conn = self._open_connection()
        self._migrate()
        if seed_demo_tasks:
            self.seed_tasks_if_empty(DEFAULT_DEMO_TASKS)

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _migrate(self) -> None:
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = {
                int(row["version"])
                for row in self._conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, script in MIGRATIONS:
                if version in applied:
                    continue
                self._conn.executescript(script)
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, utc_now_iso()),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self.flush_buffered_writes()
            self._conn.close()

    def _execute_write(self, sql: str, params: tuple[Any, ...] = ()) -> bool:
        with self._lock:
            if self._pending_writes:
                self.flush_buffered_writes()
            try:
                self._conn.execute(sql, params)
                self._conn.commit()
                self.write_degraded = False
                self.last_write_error = ""
                return True
            except sqlite3.Error as exc:
                self.write_degraded = True
                self.last_write_error = str(exc)
                self._pending_writes.append(BufferedWrite(sql=sql, params=params))
                return False

    def flush_buffered_writes(self) -> int:
        flushed = 0
        with self._lock:
            while self._pending_writes:
                item = self._pending_writes[0]
                try:
                    self._conn.execute(item.sql, item.params)
                    self._conn.commit()
                    self._pending_writes.popleft()
                    flushed += 1
                except sqlite3.Error as exc:
                    self.write_degraded = True
                    self.last_write_error = str(exc)
                    return flushed
            if not self._pending_writes:
                self.write_degraded = False
                self.last_write_error = ""
        return flushed

    # -- tasks ------------------------------------------------------------------

    def seed_tasks_if_empty(self, tasks: tuple[dict[str, Any], ...]) -> None:
        with self._lock:
            count = self._conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            if count > 0:
                return
            now = utc_now_iso()
            for task in tasks:
                self._conn.execute(
                    "INSERT OR IGNORE INTO tasks (id, name, target, base_done, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (task["id"], task["name"], int(task["target"]), int(task.get("base_done", 0)), now),
                )
            self._conn.commit()

    def upsert_task(self, task_id: str, name: str, target: int, base_done: int = 0) -> None:
        self._execute_write(
            """
            INSERT INTO tasks (id, name, target, base_done, active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, target=excluded.target, active=1
            """,
            (task_id, name, int(target), int(base_done), utc_now_iso()),
        )

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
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
            ).fetchall()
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
        self._execute_write(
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
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM batches WHERE state IN ('draft', 'open', 'ending') ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            return self._row_to_batch(row)

    def get_latest_closed_batch(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM batches WHERE state = 'closed' ORDER BY ended_at DESC, started_at DESC LIMIT 1"
            ).fetchone()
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
        self._execute_write(
            "INSERT OR REPLACE INTO runs (run_id, device, config_hash, args_json, started_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, device, config_hash, json.dumps(args, ensure_ascii=False), utc_now_iso()),
        )

    def record_run_end(self, run_id: str) -> None:
        self._execute_write(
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
        self._execute_write(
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
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM acceptances WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            revision = int(row[0]) + 1
        self._execute_write(
            """
            INSERT INTO acceptances (session_id, revision, outcome, wearer, tags_json, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, revision, outcome, wearer, json.dumps(tags, ensure_ascii=False), notes, utc_now_iso()),
        )
        return revision

    def replace_segment_marks(self, session_id: str, marks: list[dict[str, Any]]) -> None:
        self._execute_write("DELETE FROM marks WHERE session_id = ?", (session_id,))
        for mark in marks:
            self._execute_write(
                "INSERT INTO marks (session_id, tag, note, elapsed_s, wall_time) VALUES (?, ?, ?, ?, ?)",
                (
                    session_id,
                    str(mark["tag"]),
                    str(mark.get("note", "")),
                    float(mark.get("elapsed_s", 0.0)),
                    str(mark.get("wall_time") or utc_now_iso()),
                ),
            )

    def append_segment_event(self, session_id: str, kind: str, detail: dict[str, Any] | None = None) -> None:
        self._execute_write(
            "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (session_id, kind, json.dumps(detail or {}, ensure_ascii=False), utc_now_iso()),
        )

    def list_batch_segments(self, batch_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.*,
                       (SELECT a.outcome FROM acceptances a WHERE a.session_id = s.session_id ORDER BY a.revision DESC LIMIT 1) AS latest_outcome,
                       (SELECT a.wearer FROM acceptances a WHERE a.session_id = s.session_id ORDER BY a.revision DESC LIMIT 1) AS latest_wearer,
                       (SELECT a.notes FROM acceptances a WHERE a.session_id = s.session_id ORDER BY a.revision DESC LIMIT 1) AS latest_notes,
                       (SELECT a.tags_json FROM acceptances a WHERE a.session_id = s.session_id ORDER BY a.revision DESC LIMIT 1) AS latest_tags
                FROM segments s
                WHERE s.batch_id = ?
                ORDER BY s.seq ASC, s.created_at ASC
                """,
                (batch_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                out.append(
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
                )
            return out

    def list_segment_marks(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT tag, note, elapsed_s, wall_time FROM marks WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def has_segment(self, session_id: str) -> bool:
        with self._lock:
            return self._conn.execute(
                "SELECT 1 FROM segments WHERE session_id = ?", (session_id,),
            ).fetchone() is not None

    def count_todo_segments(self) -> tuple[int, int]:
        """Return (saved_segments_count, deferred_segments_count) across all batches."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN result = 'saved' THEN 1 ELSE 0 END), 0) AS saved_cnt,
                    COALESCE(SUM(CASE WHEN status = 'deferred' THEN 1 ELSE 0 END), 0) AS deferred_cnt
                FROM segments
                """
            ).fetchone()
            return int(row["saved_cnt"]), int(row["deferred_cnt"])

    # -- acks & wizard ----------------------------------------------------------

    def set_ack(self, item: str, *, checked: bool, batch_id: str | None = None, valid_until: str | None = None) -> None:
        self._execute_write(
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
        with self._lock:
            rows = self._conn.execute("SELECT * FROM acks").fetchall()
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
            self._execute_write("DELETE FROM wizard_state WHERE batch_id = ?", (batch_id,))
            return
        self._execute_write(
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
        with self._lock:
            row = self._conn.execute("SELECT * FROM wizard_state WHERE batch_id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            return {
                "robot_supported": bool(row["robot_supported"]),
                "exited": bool(row["exited"]),
                "board_closed": bool(row["board_closed"]),
            }

    # -- settings ---------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        self._execute_write(
            """
            INSERT INTO settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
        )
