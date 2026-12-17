"""B10 data-domain records (Migration v3): QC, archive marks, derived outputs, redo requests, jobs.

Business facts only. Every read returns plain dicts so the library layer can merge them with
file facts without holding the SQLite lock.
"""

from __future__ import annotations

from collections import defaultdict
import json
import sqlite3
from typing import Any

from .schema import IMPORTED_BATCH_ID
from .sqlite import SQLiteEngine, Statement, utc_now_iso


class WriteFailed(RuntimeError):
    """A write that must be durable (e.g. a redo request) could not be committed."""


def _loads(text: str | None, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


class DataRecords:
    """Reads and append-only writes for the data module, sharing the AppStore engine."""

    def __init__(self, db: SQLiteEngine) -> None:
        self._db = db

    def execute(self, statements: list[Statement]) -> None:
        """Run raw statements atomically (mock fixtures only)."""
        if not self._db.execute_writes(statements):
            raise WriteFailed(self._db.last_write_error or "写入失败")

    # -- sheets (capture records read for the data page) ----------------------------

    def batches(self) -> dict[str, dict[str, Any]]:
        rows = self._db.fetchall("SELECT * FROM batches")
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            meta = _loads(row["meta_json"], {})
            out[row["id"]] = {
                "id": row["id"],
                "name": row["name"],
                "task": row["task_name"],
                "trial": bool(row["trial"]),
                "device": row["device"],
                "wearer": row["wearer"] or None,
                "state": row["state"],
                "started_at": row["started_at"],
                "imported": row["id"] == IMPORTED_BATCH_ID or bool(meta.get("imported")),
            }
        return out

    def sheets(self) -> dict[str, dict[str, Any]]:
        """Every segment with its full acceptance history, marks and run config, keyed by session_id."""
        segs = self._db.fetchall(
            """
            SELECT s.*, r.config_hash AS config_hash
            FROM segments s LEFT JOIN runs r ON r.run_id = s.run_id
            """
        )
        accs: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._db.fetchall("SELECT * FROM acceptances ORDER BY session_id, revision, id"):
            accs[row["session_id"]].append({
                "revision": int(row["revision"]),
                "outcome": row["outcome"],
                "wearer": row["wearer"],
                "tags": _loads(row["tags_json"], []),
                "note": row["notes"] or "",
                "at": row["created_at"],
            })
        marks: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._db.fetchall("SELECT * FROM marks ORDER BY session_id, elapsed_s, id"):
            marks[row["session_id"]].append({
                "tag": row["tag"], "note": row["note"] or "", "elapsed_s": float(row["elapsed_s"]), "wall_time": row["wall_time"],
            })
        return {
            row["session_id"]: {
                "session_id": row["session_id"],
                "batch_id": row["batch_id"],
                "run_id": row["run_id"],
                "config_hash": row["config_hash"],
                "seq": int(row["seq"]),
                "trial": bool(row["trial"]),
                "origin": row["origin"],
                "status": row["status"],
                "result": row["result"],
                "duration_s": float(row["duration_s"]),
                "created_at": row["created_at"],
                "acceptances": accs.get(row["session_id"], []),
                "marks": marks.get(row["session_id"], []),
            }
            for row in segs
        }

    def segment_events(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._db.fetchall("SELECT * FROM segment_events ORDER BY id"):
            out[row["session_id"]].append({"kind": row["kind"], "detail": _loads(row["detail_json"], {}), "at": row["created_at"]})
        return out

    def append_event(self, session_id: str, kind: str, detail: dict[str, Any] | None = None) -> None:
        self._db.execute_write(
            "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (session_id, kind, json.dumps(detail or {}, ensure_ascii=False), utc_now_iso()),
        )

    def supplement(
        self,
        session_id: str,
        *,
        outcome: str,
        wearer: str,
        note: str,
        anchor: dict[str, Any] | None,
    ) -> int:
        """Append an acceptance revision; create the imported anchor row first when there is no segment.

        Returns the new revision. A deferred segment becomes accepted.
        """
        with self._db.lock:
            exists = self._db.fetchone("SELECT status FROM segments WHERE session_id = ?", (session_id,))
            row = self._db.fetchone("SELECT COALESCE(MAX(revision), 0) FROM acceptances WHERE session_id = ?", (session_id,))
            revision = (int(row[0]) if row is not None else 0) + 1
            now = utc_now_iso()
            statements: list[Statement] = []
            if exists is None:
                a = anchor or {}
                statements.append((
                    """
                    INSERT INTO segments (session_id, request_id, batch_id, run_id, seq, trial, origin, result,
                                          counts_final, missing_topics_json, duration_s, status, created_at)
                    VALUES (?, ?, ?, NULL, 0, 0, 'imported', ?, ?, ?, ?, 'accepted', ?)
                    """,
                    (
                        session_id, str(a.get("request_id") or ""), IMPORTED_BATCH_ID, str(a.get("result") or "saved"),
                        1 if a.get("counts_final", True) else 0,
                        json.dumps(a.get("missing_topics") or [], ensure_ascii=False),
                        float(a.get("duration_s") or 0.0), now,
                    ),
                ))
            elif exists["status"] == "deferred":
                statements.append(("UPDATE segments SET status = 'accepted' WHERE session_id = ?", (session_id,)))
            statements.append((
                "INSERT INTO acceptances (session_id, revision, outcome, wearer, tags_json, notes, created_at) VALUES (?, ?, ?, ?, '[]', ?, ?)",
                (session_id, revision, outcome, wearer, note, now),
            ))
            statements.append((
                "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, 'acceptance_revised', ?, ?)",
                (session_id, json.dumps({"revision": revision}, ensure_ascii=False), now),
            ))
            if not self._db.execute_writes(statements):
                raise WriteFailed("记录单暂不可保存")
            return revision

    # -- QC -------------------------------------------------------------------------

    def qc_records(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._db.fetchall("SELECT * FROM qc_records ORDER BY session_id, revision"):
            out[row["session_id"]].append(self._qc_row(row))
        return out

    @staticmethod
    def _qc_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "revision": int(row["revision"]),
            "conclusion": row["conclusion"],
            "reason": row["reason"] or "",
            "ranges": _loads(row["ranges_json"], []),
            "l3": _loads(row["l3_checks_json"], {}),
            "acked": _loads(row["acked_warnings_json"], []),
            "operator": row["operator"],
            "at": row["created_at"],
        }

    def append_qc(
        self,
        session_id: str,
        *,
        conclusion: str,
        reason: str,
        ranges: list[str],
        l3: dict[str, bool],
        acked: list[str],
        operator: str,
    ) -> int:
        with self._db.lock:
            row = self._db.fetchone("SELECT COALESCE(MAX(revision), 0) FROM qc_records WHERE session_id = ?", (session_id,))
            revision = (int(row[0]) if row is not None else 0) + 1
            now = utc_now_iso()
            ok = self._db.execute_writes([
                (
                    """
                    INSERT INTO qc_records (session_id, revision, conclusion, reason, ranges_json, l3_checks_json,
                                            acked_warnings_json, operator, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, revision, conclusion, reason, json.dumps(ranges, ensure_ascii=False),
                     json.dumps(l3, ensure_ascii=False), json.dumps(acked), operator, now),
                ),
                (
                    "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, 'qc_saved', ?, ?)",
                    (session_id, json.dumps({"revision": revision, "conclusion": conclusion}), now),
                ),
            ])
            if not ok:
                raise WriteFailed("质检结论暂不可保存")
            return revision

    # -- archive --------------------------------------------------------------------

    def archive_marks(self) -> dict[str, dict[str, Any]]:
        return {
            row["session_id"]: {"location": row["location"] or "", "operator": row["operator"], "at": row["archived_at"]}
            for row in self._db.fetchall("SELECT * FROM archive_marks")
        }

    def set_archive(self, session_id: str, *, operator: str, location: str) -> None:
        now = utc_now_iso()
        ok = self._db.execute_writes([
            (
                """
                INSERT INTO archive_marks (session_id, location, operator, archived_at, updated_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET location=excluded.location, operator=excluded.operator,
                    updated_at=excluded.updated_at
                """,
                (session_id, location, operator, now, now),
            ),
            (
                "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, 'archived', ?, ?)",
                (session_id, json.dumps({"operator": operator, "location": location}, ensure_ascii=False), now),
            ),
        ])
        if not ok:
            raise WriteFailed("归档标记暂不可保存")

    # -- derived outputs --------------------------------------------------------------

    def derived(self) -> dict[str, dict[str, Any]]:
        return {
            row["derived_id"]: {
                "derived_id": row["derived_id"],
                "source_session_id": row["source_session_id"],
                "kind": row["kind"],
                "rel_path": row["rel_path"],
                "params": _loads(row["params_json"], {}),
                "created_at": row["created_at"],
            }
            for row in self._db.fetchall("SELECT * FROM derived_sessions")
        }

    def register_derived(self, derived_id: str, source_session_id: str, kind: str, rel_path: str, params: dict[str, Any]) -> None:
        self._db.execute_write(
            """
            INSERT INTO derived_sessions (derived_id, source_session_id, kind, rel_path, params_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(derived_id) DO UPDATE SET source_session_id=excluded.source_session_id, params_json=excluded.params_json
            """,
            (derived_id, source_session_id, kind, rel_path, json.dumps(params), utc_now_iso()),
        )

    def forget_derived(self, derived_id: str) -> None:
        self._db.execute_write("DELETE FROM derived_sessions WHERE derived_id = ?", (derived_id,))

    # -- redo requests (one per source segment, durable before success) -----------------

    def redo_requests(self) -> dict[str, dict[str, Any]]:
        return {
            row["session_id"]: dict(row)
            for row in self._db.fetchall("SELECT * FROM redo_requests")
        }

    def redo_count(self, batch_id: str) -> int:
        """Field redo segments ∪ data-page redo requests, counted once per source session."""
        row = self._db.fetchone(
            """
            SELECT COUNT(*) FROM (
                SELECT session_id FROM segments WHERE batch_id = ? AND status = 'redo'
                UNION
                SELECT session_id FROM redo_requests WHERE batch_id = ?
            )
            """,
            (batch_id, batch_id),
        )
        return int(row[0]) if row is not None else 0

    def request_redo(self, session_id: str, *, batch_id: str, qc_revision: int, reason: str) -> bool:
        """Insert the request in one transaction; returns False when it already existed."""
        with self._db.lock:
            if self._db.fetchone("SELECT 1 FROM redo_requests WHERE session_id = ?", (session_id,)) is not None:
                return False
            now = utc_now_iso()
            ok = self._db.execute_writes([
                (
                    "INSERT INTO redo_requests (session_id, batch_id, qc_revision, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                    (session_id, batch_id, qc_revision, reason, now),
                ),
                (
                    "INSERT INTO segment_events (session_id, kind, detail_json, created_at) VALUES (?, 'redo_requested', ?, ?)",
                    (session_id, json.dumps({"batch_id": batch_id, "qc_revision": qc_revision, "reason": reason}, ensure_ascii=False), now),
                ),
            ])
            if not ok:
                raise WriteFailed("重采登记暂不可保存")
            return True

    # -- jobs -------------------------------------------------------------------------

    def save_job(self, job: dict[str, Any]) -> None:
        now = utc_now_iso()
        statements: list[Statement] = [(
            """
            INSERT INTO jobs (id, kind, state, options_json, total_items, succeeded_items, failed_items, error_json,
                              created_at, updated_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state=excluded.state, options_json=excluded.options_json,
                total_items=excluded.total_items, succeeded_items=excluded.succeeded_items,
                failed_items=excluded.failed_items, error_json=excluded.error_json,
                updated_at=excluded.updated_at, finished_at=excluded.finished_at
            """,
            (
                job["id"], job["kind"], job["state"], json.dumps(job.get("options") or {}, ensure_ascii=False),
                len(job["items"]), sum(1 for i in job["items"] if i["state"] == "succeeded"),
                sum(1 for i in job["items"] if i["state"] in ("failed", "interrupted")),
                json.dumps(job.get("error"), ensure_ascii=False) if job.get("error") else None,
                job.get("created_at") or now, now, job.get("finished_at"),
            ),
        ), ("DELETE FROM job_items WHERE job_id = ?", (job["id"],))]
        for item in job["items"]:
            statements.append((
                """
                INSERT INTO job_items (job_id, session_id, state, stage, progress, resumable, error_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["id"], item["session_id"], item["state"], item.get("stage_text") or "",
                    float(item.get("progress") or 0.0), 1 if item.get("resumable") else 0,
                    json.dumps(item.get("error"), ensure_ascii=False) if item.get("error") else None, now,
                ),
            ))
        self._db.execute_writes(statements)

    def load_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        jobs = self._db.fetchall("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
        out = []
        for row in jobs:
            items = self._db.fetchall("SELECT * FROM job_items WHERE job_id = ? ORDER BY id", (row["id"],))
            out.append({
                "id": row["id"],
                "kind": row["kind"],
                "state": row["state"],
                "options": _loads(row["options_json"], {}),
                "error": _loads(row["error_json"], None),
                "created_at": row["created_at"],
                "finished_at": row["finished_at"],
                "items": [
                    {
                        "session_id": i["session_id"], "state": i["state"], "stage_text": i["stage"],
                        "progress": float(i["progress"]), "resumable": bool(i["resumable"]),
                        "error": _loads(i["error_json"], None),
                    }
                    for i in items
                ],
            })
        return out
