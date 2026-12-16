"""B10 storage for B11: task mirror rows, progress aggregation and the report outbox (tasks.md §9)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from .sqlite import SQLiteEngine, Statement, WriteStatus, utc_now_iso

if TYPE_CHECKING:
    from ..platform.dto import PlatformTask

UNRESOLVED_REPORT_STATES = ("pending", "sending", "failed", "rejected")

# §9.2: one row per task with the closed-batch aggregates B11 needs. Batches join 1:1 with their
# valid-segment count and their `kind='batch'` report, so SUMs never double count.
_PROGRESS_SELECT = """
SELECT t.*,
       COALESCE(SUM(CASE WHEN b.state = 'closed'
                          AND (r.state IN ('pending', 'sending', 'failed')
                               OR (t.source = 'local' AND r.report_id IS NULL))
                         THEN CASE WHEN t.source = 'local' THEN COALESCE(v.valid, 0) ELSE r.valid_count END
                         ELSE 0 END), 0) AS pending,
       COALESCE(SUM(CASE WHEN b.state = 'closed' AND r.state = 'rejected'
                         THEN r.valid_count ELSE 0 END), 0) AS rejected,
       COALESCE(SUM(CASE WHEN b.state = 'closed' AND r.state IN ('pending', 'sending') THEN 1 ELSE 0 END), 0) AS n_queued,
       COALESCE(SUM(CASE WHEN b.state = 'closed' AND r.state = 'failed' THEN 1 ELSE 0 END), 0) AS n_failed,
       COALESCE(SUM(CASE WHEN b.state = 'closed' AND r.state = 'rejected' THEN 1 ELSE 0 END), 0) AS n_rejected,
       COUNT(b.id) AS n_batches,
       MAX(CASE WHEN b.state = 'closed' THEN b.ended_at END) AS last_closed_at
FROM tasks t
LEFT JOIN batches b ON b.task_id = t.id AND b.trial = 0
LEFT JOIN (SELECT batch_id, COUNT(*) AS valid FROM segments
           WHERE origin != 'external' AND status IN ('accepted', 'deferred')
           GROUP BY batch_id) v ON v.batch_id = b.id
LEFT JOIN task_reports r ON r.batch_id = b.id AND r.kind = 'batch'
"""


@dataclass(frozen=True)
class TaskUpsert:
    """One mirror write planned by the sync / report merge."""

    local_id: str
    new: bool
    task: PlatformTask
    assigned: bool | None  # None keeps the current assignment flag (report-only checkpoints)


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    out: dict[str, Any] = {
        "id": row["id"],
        "source": row["source"],
        "platform_task_id": row["platform_task_id"],
        "account_id": row["account_id"],
        "assigned": bool(row["assigned"]),
        "active": bool(row["active"]),
        "code": row["name"],
        "title": row["title"] or row["name"],
        "status": row["status"],
        "target": int(row["target"]),
        "platform_done": int(row["platform_done"]),
        "priority": row["priority"],
        "due_date": row["due_date"],
        "requirements": json.loads(row["requirements_json"] or "{}"),
        "instruction": row["instruction"] or "",
        "references": json.loads(row["references_json"] or "[]"),
        "note": row["note"] or "",
        "assigned_by": row["assigned_by"],
        "assigned_at": row["assigned_at"],
        "completed_at": row["completed_at"],
        "remote_revision": int(row["remote_revision"]),
        "synced_at": row["synced_at"],
        "created_at": row["created_at"],
    }
    if "pending" in keys:
        out.update(
            pending=int(row["pending"]),
            rejected=int(row["rejected"]),
            n_queued=int(row["n_queued"]),
            n_failed=int(row["n_failed"]),
            n_rejected=int(row["n_rejected"]),
            n_batches=int(row["n_batches"]),
            last_closed_at=row["last_closed_at"],
        )
    return out


def _report_row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["payload"] = json.loads(out.pop("payload_json") or "{}")
    return out


def batch_upsert_statement(batch: dict[str, Any]) -> Statement:
    return (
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


def _mirror_values(task: PlatformTask) -> tuple[Any, ...]:
    return (
        task.code,
        task.title,
        task.status,
        task.target,
        task.platform_done,
        task.priority,
        task.due_date,
        json.dumps(task.requirements, ensure_ascii=False, sort_keys=True),
        task.instruction,
        json.dumps(task.references, ensure_ascii=False),
        task.note,
        task.assigned_by,
        task.assigned_at,
        task.completed_at,
        task.updated_at,
        task.revision,
    )


class TaskStoreMixin:
    """Mixed into `AppStore`; owns every SQL statement touching `tasks` mirror columns and `task_reports`."""

    _db: SQLiteEngine

    # -- task mirror ------------------------------------------------------------

    def task_progress_rows(self, account_id: str | None) -> list[dict[str, Any]]:
        """Active legacy local tasks plus this account's platform rows, with §2.2 aggregates."""
        rows = self._db.fetchall(
            _PROGRESS_SELECT
            + " WHERE (t.source = 'local' AND t.active = 1) OR (t.source = 'platform' AND t.account_id = ?)"
            + " GROUP BY t.id ORDER BY t.created_at ASC, t.id ASC",
            (account_id or "",),
        )
        return [_row_to_task(r) for r in rows]

    def task_progress_row(self, task_id: str) -> dict[str, Any] | None:
        row = self._db.fetchone(_PROGRESS_SELECT + " WHERE t.id = ? GROUP BY t.id", (task_id,))
        return _row_to_task(row) if row is not None else None

    def platform_task_rows(self, account_id: str) -> dict[str, dict[str, Any]]:
        """This account's platform mirror rows keyed by platform task id (merge planning)."""
        rows = self._db.fetchall(
            "SELECT * FROM tasks WHERE source = 'platform' AND account_id = ?",
            (account_id,),
        )
        return {r["platform_task_id"]: _row_to_task(r) for r in rows}

    def tasks_with_batches(self, task_ids: list[str]) -> set[str]:
        if not task_ids:
            return set()
        marks = ",".join("?" for _ in task_ids)
        rows = self._db.fetchall(f"SELECT DISTINCT task_id FROM batches WHERE task_id IN ({marks})", tuple(task_ids))
        return {r["task_id"] for r in rows}

    def apply_task_merge(
        self,
        account_id: str,
        *,
        upserts: list[TaskUpsert],
        unassign_ids: list[str] = (),  # type: ignore[assignment]
        delete_ids: list[str] = (),  # type: ignore[assignment]
        acked_report_ids: list[str] = (),  # type: ignore[assignment]
        now_iso: str | None = None,
    ) -> WriteStatus:
        """Write mirror rows and report confirmations from one checkpoint set in a single transaction."""
        now = now_iso or utc_now_iso()
        statements: list[Statement] = []
        for up in upserts:
            values = _mirror_values(up.task)
            if up.new:
                statements.append((
                    """
                    INSERT INTO tasks (
                        id, name, title, status, target, platform_done, priority, due_date, requirements_json,
                        instruction, references_json, note, assigned_by, assigned_at, completed_at,
                        remote_updated_at, remote_revision, base_done, active, created_at, source,
                        platform_task_id, account_id, assigned, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, 'platform', ?, ?, ?, ?)
                    """,
                    (up.local_id, *values, now, up.task.task_id, account_id, 1 if up.assigned is not False else 0, now),
                ))
            else:
                statements.append((
                    """
                    UPDATE tasks SET
                        name = ?, title = ?, status = ?, target = ?, platform_done = ?, priority = ?, due_date = ?,
                        requirements_json = ?, instruction = ?, references_json = ?, note = ?, assigned_by = ?,
                        assigned_at = ?, completed_at = ?, remote_updated_at = ?, remote_revision = ?,
                        assigned = COALESCE(?, assigned), synced_at = ?
                    WHERE id = ? AND source = 'platform'
                    """,
                    (*values, None if up.assigned is None else int(up.assigned), now, up.local_id),
                ))
        for task_id in unassign_ids:
            statements.append(("UPDATE tasks SET assigned = 0, synced_at = ? WHERE id = ? AND source = 'platform'", (now, task_id)))
        for task_id in delete_ids:
            statements.append(("DELETE FROM tasks WHERE id = ? AND source = 'platform'", (task_id,)))
        for report_id in acked_report_ids:
            statements.append((
                "UPDATE task_reports SET state = 'acked', acked_at = ?, next_attempt_at = NULL, last_error = NULL, "
                "reject_code = NULL WHERE report_id = ? AND state != 'acked'",
                (now, report_id),
            ))
        return self._db.execute_writes_status(statements)

    # -- report outbox ----------------------------------------------------------

    def unresolved_reports(self, account_id: str) -> list[dict[str, Any]]:
        """Not-yet-acked batch reports of this account with the platform task they belong to."""
        rows = self._db.fetchall(
            f"""
            SELECT r.report_id, r.task_id, r.state, r.created_at, t.platform_task_id
            FROM task_reports r JOIN tasks t ON t.id = r.task_id
            WHERE r.account_id = ? AND r.kind = 'batch'
              AND r.state IN ({",".join("?" for _ in UNRESOLVED_REPORT_STATES)})
            ORDER BY r.created_at ASC, r.report_id ASC
            """,
            (account_id, *UNRESOLVED_REPORT_STATES),
        )
        return [dict(r) for r in rows]

    def due_reports(self, account_id: str, now_iso: str) -> list[dict[str, Any]]:
        rows = self._db.fetchall(
            """
            SELECT r.*, t.platform_task_id FROM task_reports r JOIN tasks t ON t.id = r.task_id
            WHERE r.account_id = ? AND r.kind = 'batch'
              AND (r.state = 'pending' OR (r.state = 'failed' AND (r.next_attempt_at IS NULL OR r.next_attempt_at <= ?)))
            ORDER BY r.created_at ASC, r.report_id ASC
            """,
            (account_id, now_iso),
        )
        return [_report_row(r) for r in rows]

    def next_report_attempt_at(self, account_id: str) -> str | None:
        row = self._db.fetchone(
            "SELECT MIN(next_attempt_at) FROM task_reports WHERE account_id = ? AND state = 'failed'",
            (account_id,),
        )
        return row[0] if row is not None else None

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        row = self._db.fetchone(
            "SELECT r.*, t.platform_task_id FROM task_reports r LEFT JOIN tasks t ON t.id = r.task_id WHERE r.report_id = ?",
            (report_id,),
        )
        return _report_row(row) if row is not None else None

    def get_batch_report(self, batch_id: str) -> dict[str, Any] | None:
        row = self._db.fetchone("SELECT * FROM task_reports WHERE batch_id = ? AND kind = 'batch'", (batch_id,))
        return _report_row(row) if row is not None else None

    def update_report(self, report_id: str, **fields: Any) -> bool:
        allowed = {"state", "attempts", "next_attempt_at", "last_error", "reject_code", "acked_at"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown report fields: {sorted(unknown)}")
        if not fields:
            return True
        cols = ", ".join(f"{k} = ?" for k in fields)
        return self._db.execute_write(f"UPDATE task_reports SET {cols} WHERE report_id = ?", (*fields.values(), report_id))

    def expedite_failed_reports(self, account_id: str) -> None:
        """A successful sync proves the platform is reachable: retry failed reports right away."""
        self._db.execute_write(
            "UPDATE task_reports SET next_attempt_at = NULL WHERE account_id = ? AND state = 'failed'",
            (account_id,),
        )

    def reset_sending_reports(self) -> None:
        """After a restart a `sending` report may or may not have reached the platform: resend it."""
        self._db.execute_write("UPDATE task_reports SET state = 'pending' WHERE state = 'sending'")

    def requeue_rejected_report(self, report_id: str) -> bool:
        with self._db.lock:
            row = self._db.fetchone("SELECT state FROM task_reports WHERE report_id = ?", (report_id,))
            if row is None or row["state"] != "rejected":
                return False
            return self._db.execute_write(
                "UPDATE task_reports SET state = 'pending', attempts = 0, next_attempt_at = NULL, reject_code = NULL "
                "WHERE report_id = ? AND state = 'rejected'",
                (report_id,),
            )

    def task_batch_rows(self, task_id: str) -> list[dict[str, Any]]:
        """Closed, non-trial batches of a task (newest first) with valid count and report row."""
        rows = self._db.fetchall(
            """
            SELECT b.id, b.name, b.started_at, b.ended_at, b.wearer, b.task_name,
                   COALESCE(v.valid, 0) AS valid,
                   r.report_id, r.state AS report_state, r.valid_count, r.attempts, r.next_attempt_at,
                   r.last_error, r.reject_code, r.acked_at
            FROM batches b
            LEFT JOIN (SELECT batch_id, COUNT(*) AS valid FROM segments
                       WHERE origin != 'external' AND status IN ('accepted', 'deferred')
                       GROUP BY batch_id) v ON v.batch_id = b.id
            LEFT JOIN task_reports r ON r.batch_id = b.id AND r.kind = 'batch'
            WHERE b.task_id = ? AND b.trial = 0 AND b.state = 'closed'
            ORDER BY b.started_at DESC, b.id DESC
            """,
            (task_id,),
        )
        return [dict(r) for r in rows]

    def close_batch_with_report(self, batch: dict[str, Any], report: dict[str, Any] | None) -> WriteStatus:
        """Atomically close a batch, clear its wizard row and enqueue its report (tasks.md §6.1)."""
        statements: list[Statement] = [
            batch_upsert_statement(batch),
            ("DELETE FROM wizard_state WHERE batch_id = ?", (batch["id"],)),
        ]
        if report is not None:
            statements.append((
                """
                INSERT OR IGNORE INTO task_reports (
                    report_id, kind, task_id, batch_id, account_id, valid_count, payload_json, state, attempts, created_at
                ) VALUES (?, 'batch', ?, ?, ?, ?, ?, 'pending', 0, ?)
                """,
                (
                    report["report_id"],
                    report["task_id"],
                    batch["id"],
                    report["account_id"],
                    int(report["valid_count"]),
                    json.dumps(report["payload"], ensure_ascii=False, sort_keys=True),
                    report.get("created_at") or utc_now_iso(),
                ),
            ))
        return self._db.execute_writes_status(statements)
