"""Thread-safe SQLite (WAL) execution engine with strict FIFO write-failure buffering."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
import threading
from typing import Any, Literal

from .schema import apply_migrations


logger = logging.getLogger(__name__)

Statement = tuple[str, tuple[Any, ...]]
WriteStatus = Literal["committed", "buffered", "rejected"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class BufferedWrite:
    """An atomic group of SQL statements buffered for deferred FIFO replay."""

    statements: tuple[Statement, ...]


class SQLiteEngine:
    """Owns SQLite WAL connection lifecycle, locking, transactions, and degraded write buffering."""

    def __init__(self, db_path: Path, *, max_pending_writes: int = 512) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        if max_pending_writes <= 0:
            raise ValueError("max_pending_writes must be positive")
        self._max_pending_writes = max_pending_writes
        self._pending_writes: deque[BufferedWrite] = deque()
        self.write_degraded = False
        self.last_write_error = ""
        self.write_buffer_overflow_count = 0
        self._conn = self._open_connection()
        try:
            with self._lock:
                apply_migrations(self._conn, now_fn=utc_now_iso)
        except Exception:
            self._conn.close()
            raise

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    @property
    def pending_write_count(self) -> int:
        with self._lock:
            return len(self._pending_writes)

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _rollback_quietly(self) -> None:
        try:
            if self._conn.in_transaction:
                self._conn.rollback()
        except sqlite3.Error:
            pass

    def _run_transaction(self, statements: Sequence[Statement]) -> None:
        for sql, params in statements:
            self._conn.execute(sql, params)
        self._conn.commit()

    def _enqueue(self, item: BufferedWrite) -> bool:
        if len(self._pending_writes) >= self._max_pending_writes:
            self.write_buffer_overflow_count += 1
            self.last_write_error = (
                f"SQLite write buffer full ({self._max_pending_writes} entries); "
                f"rejected {self.write_buffer_overflow_count} write group(s)"
            )
            logger.error(self.last_write_error)
            return False
        self._pending_writes.append(item)
        return True

    def execute_write(self, sql: str, params: tuple[Any, ...] = ()) -> bool:
        return self.execute_writes(((sql, params),))

    def execute_writes(self, statements: Sequence[Statement]) -> bool:
        """Execute one or more SQL statements atomically; buffer in strict FIFO order on failure."""
        return self.execute_writes_status(statements) == "committed"

    def execute_writes_status(self, statements: Sequence[Statement]) -> WriteStatus:
        """Like `execute_writes`, but report whether the group committed, was buffered, or was dropped."""
        batch = tuple((sql, tuple(params)) for sql, params in statements)
        if not batch:
            return "committed"

        with self._lock:
            if self._pending_writes:
                self.flush_buffered_writes()
                if self._pending_writes:
                    # Keep strict FIFO ordering and never clear write_degraded while older writes remain buffered.
                    self.write_degraded = True
                    return "buffered" if self._enqueue(BufferedWrite(statements=batch)) else "rejected"

            try:
                self._run_transaction(batch)
                if self.write_degraded:
                    logger.info("SQLite writes recovered")
                self.write_degraded = False
                self.last_write_error = ""
                return "committed"
            except sqlite3.Error as exc:
                self._rollback_quietly()
                was_degraded = self.write_degraded
                self.write_degraded = True
                self.last_write_error = str(exc)
                if not was_degraded:
                    logger.warning("SQLite write failed; entering degraded buffer mode: %s", exc)
                return "buffered" if self._enqueue(BufferedWrite(statements=batch)) else "rejected"

    def try_writes(self, statements: Sequence[Statement]) -> bool:
        """Execute statements atomically without buffering; return False (and change nothing) on failure.

        For writes whose caller must not proceed unless they are durable (e.g. issuing a login session).
        Older buffered writes are replayed first so FIFO order is kept; if they cannot be, this fails too.
        """
        batch = tuple((sql, tuple(params)) for sql, params in statements)
        with self._lock:
            if self._pending_writes:
                self.flush_buffered_writes()
                if self._pending_writes:
                    return False
            try:
                self._run_transaction(batch)
                return True
            except sqlite3.Error as exc:
                self._rollback_quietly()
                logger.warning("SQLite strict write failed: %s", exc)
                return False

    def flush_buffered_writes(self) -> int:
        """Replay buffered writes in strict FIFO order; stop at the first failure."""
        flushed = 0
        with self._lock:
            had_pending = bool(self._pending_writes)
            while self._pending_writes:
                item = self._pending_writes[0]
                try:
                    self._run_transaction(item.statements)
                    self._pending_writes.popleft()
                    flushed += 1
                except sqlite3.Error as exc:
                    self._rollback_quietly()
                    self.write_degraded = True
                    self.last_write_error = str(exc)
                    return flushed
            if not self._pending_writes:
                if self.write_degraded or had_pending:
                    logger.info("SQLite write buffer flushed (%d write(s) recovered)", flushed)
                self.write_degraded = False
                self.last_write_error = ""
        return flushed

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self.flush_buffered_writes()
            self._conn.close()
