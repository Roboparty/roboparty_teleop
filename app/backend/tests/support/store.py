"""Store builders: canonical batch/segment rows and SQLite write-fault injection."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from typing import Any


def batch_row(batch_id: str = "b1", **fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": batch_id,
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
    return {**row, **fields}


def segment_row(session_id: str, *, batch_id: str = "b1", seq: int = 1, **fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "session_id": session_id,
        "batch_id": batch_id,
        "seq": seq,
        "trial": True,
        "origin": "page",
        "result": "saved",
        "counts_final": True,
        "missing_topics": [],
        "duration_s": 5.0,
        "status": "pending",
    }
    return {**row, **fields}


@contextmanager
def failing_inserts(db_path: Path, table: str, *, when: str = "1") -> Iterator[sqlite3.Connection]:
    """Make INSERTs into ``table`` matching ``when`` abort until the block exits.

    Yields the admin connection so a test can inspect rows the app could not see.
    """
    with closing(sqlite3.connect(str(db_path))) as admin:
        admin.execute(
            f"CREATE TRIGGER rp_test_fault BEFORE INSERT ON {table} WHEN {when} "
            "BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END;"
        )
        admin.commit()
        try:
            yield admin
        finally:
            admin.execute("DROP TRIGGER rp_test_fault")
            admin.commit()
