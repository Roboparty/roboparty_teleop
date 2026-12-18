"""B11 progress report outbox (tasks.md §6): build at close, send serially, back off, confirm."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
import uuid

from .. import __version__
from ..platform import (
    PlatformAuthError,
    PlatformError,
    PlatformProtocolError,
    PlatformRejected,
    PlatformUnavailable,
)
from .sync import StaleCheckpoint, plan_merge
from .views import add_seconds_iso, backoff_s, local, utc_iso

if TYPE_CHECKING:
    from .service import TaskService

logger = logging.getLogger(__name__)

REPORT_SCHEMA = 1
MAX_IDLE_S = 60.0


def valid_segments(batch: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        s for s in batch.get("segments", [])
        if s.get("origin") != "external" and s.get("status") in ("accepted", "deferred")
    ]


def build_report(
    *,
    batch: dict[str, Any],
    task: dict[str, Any],
    account_id: str,
    station_id: str,
    created_at: str,
) -> dict[str, Any]:
    """Fixed report payload for a closing platform batch; `valid_count` is frozen here."""
    segs = valid_segments(batch)
    report_id = uuid.uuid4().hex
    payload = {
        "report_id": report_id,
        "task_id": task["platform_task_id"],
        "code": batch.get("task") or task["code"],
        "account_id": account_id,
        "station_id": station_id,
        "batch": {
            "batch_id": batch["id"],
            "name": batch["name"],
            "started_at": batch.get("started_at"),
            "ended_at": batch.get("ended_at"),
            "device": batch.get("device"),
            "wearer": batch.get("wearer") or "",
        },
        "valid_count": len(segs),
        "segments": [
            {
                "session_id": s["session_id"],
                "status": s["status"],
                "outcome": s.get("completion"),
                "duration_s": round(float(s.get("duration_s") or 0.0), 1),
            }
            for s in segs
        ],
        "client": {"app_version": __version__, "schema": REPORT_SCHEMA},
    }
    return {
        "report_id": report_id,
        "task_id": task["id"],
        "account_id": account_id,
        "valid_count": len(segs),
        "payload": payload,
        "created_at": created_at,
    }


class ReportOutbox:
    """Serial sender over committed `task_reports` rows; shares `platform_lock` with sync."""

    def __init__(self, service: TaskService) -> None:
        self._svc = service
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.process_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("任务上报循环异常")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._idle_timeout())
            except asyncio.TimeoutError:
                pass

    def _idle_timeout(self) -> float:
        svc = self._svc
        account_id = svc.session.account_id
        nxt = local(svc.store.next_report_attempt_at(account_id)) if account_id else None
        if nxt is None:
            return MAX_IDLE_S
        return max(0.05, min(MAX_IDLE_S, (nxt - svc.now()).total_seconds()))

    async def process_due(self) -> int:
        svc = self._svc
        if getattr(svc.platform, "kind", "") == "disabled" or not svc.session.can_sync or not svc.initial_sync_done:
            return 0
        account_id = svc.session.account_id
        assert account_id is not None
        sent = 0
        for row in svc.store.due_reports(account_id, utc_iso(svc.now())):
            await self.send(row["report_id"])
            sent += 1
        return sent

    async def send(self, report_id: str) -> None:
        svc = self._svc
        async with svc.platform_lock:
            row = svc.store.get_report(report_id)
            if (getattr(svc.platform, "kind", "") == "disabled" or row is None
                    or row["state"] not in ("pending", "failed") or not svc.session.can_sync):
                return
            if row["account_id"] != svc.session.account_id:
                return  # another account's report waits for that account to sign in again (§4)
            now = svc.now()
            if row["state"] == "failed" and row["next_attempt_at"] and row["next_attempt_at"] > utc_iso(now):
                return
            ptid = row["platform_task_id"]
            svc.store.update_report(report_id, state="sending")
            svc.changed()
            ids = [
                r["report_id"]
                for r in svc.store.unresolved_reports(row["account_id"])
                if r["platform_task_id"] == ptid
            ]
            if report_id not in ids:
                ids.insert(0, report_id)
            try:
                ack = await asyncio.wait_for(
                    svc.platform.report_batch(row["payload"], ids), timeout=svc.config.platform_timeout_s
                )
            except PlatformRejected as exc:
                svc.store.update_report(
                    report_id, state="rejected", attempts=int(row["attempts"]) + 1,
                    reject_code=exc.code, last_error=exc.message, next_attempt_at=None,
                )
                logger.warning("任务平台拒收上报 %s: %s %s", report_id, exc.code, exc.message)
                svc.changed()
                return
            except PlatformAuthError:
                svc.store.update_report(report_id, state="pending")
                svc.session.state = "expired"
                svc.changed()
                return
            except (PlatformUnavailable, asyncio.TimeoutError, OSError) as exc:
                return self._fail(row, str(exc) or "任务平台无法连接")
            except PlatformError as exc:
                logger.warning("任务平台上报响应异常 %s: %s", report_id, exc)
                return self._fail(row, str(exc) or "任务平台返回的数据无法识别")

            cp = ack.checkpoint
            if cp.task.task_id != ptid or ack.report_id != report_id:
                return self._fail(row, "任务平台的上报回执与请求不符")
            try:
                plan = plan_merge(
                    existing=svc.store.platform_task_rows(row["account_id"]),
                    items=[],
                    report_checks=[cp],
                    requested={ptid: ids},
                )
            except StaleCheckpoint:
                # An older checkpoint must not acknowledge on its own: keep it pending and re-query.
                svc.store.update_report(report_id, state="pending")
                svc.changed()
                svc.sync.start_now()  # internal re-query: not subject to the manual-sync window
                return
            except PlatformProtocolError as exc:
                return self._fail(row, str(exc))
            if report_id not in cp.accepted_report_ids:
                return self._fail(row, "任务平台未确认该批次的上报")
            if not svc.apply_plan(row["account_id"], plan):
                svc.store.update_report(report_id, state="pending")
                svc.changed()

    def _fail(self, row: dict[str, Any], message: str) -> None:
        svc = self._svc
        attempts = int(row["attempts"]) + 1
        delay = backoff_s(attempts, svc.config.report_retry_backoff_s)
        svc.store.update_report(
            row["report_id"],
            state="failed",
            attempts=attempts,
            last_error=message,
            next_attempt_at=add_seconds_iso(svc.now(), delay),
        )
        svc.changed()
        self.wake()

    async def retry(self, report_id: str) -> bool:
        """Operator "重新上报": rejected → pending with the same report_id and payload."""
        if not self._svc.store.requeue_rejected_report(report_id):
            return False
        self._svc.changed()
        self.wake()
        return True
