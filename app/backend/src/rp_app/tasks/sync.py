"""B11 task mirror sync (tasks.md §5) and the checkpoint merge shared with the report outbox (§2.2).

`plan_merge` is pure: it validates a set of checkpoints against the mirror and the queried report
IDs, and returns the writes to apply in one transaction. It raises `PlatformProtocolError` for
contract violations and `StaleCheckpoint` when the platform answered with an older revision than
the mirror already has (the caller re-queries instead of committing anything).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from typing import TYPE_CHECKING, Any
import uuid

from ..platform import (
    PlatformAuthError,
    PlatformError,
    PlatformProtocolError,
    PlatformTask,
    PlatformUnavailable,
    TaskCheckpoint,
)
from ..store.tasks import TaskUpsert
from .views import utc_iso

if TYPE_CHECKING:
    from .service import TaskService

logger = logging.getLogger(__name__)

SYNC_SETTING = "tasks.sync"
MAX_STALE_RETRIES = 2


class StaleCheckpoint(Exception):
    """A checkpoint is older than the mirror; nothing from that response may be committed."""


@dataclass
class MergePlan:
    upserts: list[TaskUpsert] = field(default_factory=list)
    unassign_ids: list[str] = field(default_factory=list)
    delete_ids: list[str] = field(default_factory=list)
    acked_report_ids: list[str] = field(default_factory=list)
    changed_task_ids: set[str] = field(default_factory=set)

    @property
    def empty(self) -> bool:
        return not (self.upserts or self.unassign_ids or self.delete_ids or self.acked_report_ids)


def _content(task: PlatformTask) -> dict[str, Any]:
    d = task.to_dict()
    d.pop("revision")
    d.pop("task_id")
    d.pop("updated_at")
    return d


def _row_content(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row["code"],
        "title": row["title"],
        "status": row["status"],
        "target": int(row["target"]),
        "platform_done": int(row["platform_done"]),
        "priority": row["priority"],
        "due_date": row["due_date"],
        "requirements": dict(row["requirements"] or {}),
        "instruction": row["instruction"],
        "references": [dict(r) for r in row["references"] or []],
        "note": row["note"],
        "assigned_by": row["assigned_by"],
        "assigned_at": row["assigned_at"],
        "completed_at": row["completed_at"],
    }


def plan_merge(
    *,
    existing: dict[str, dict[str, Any]],
    items: list[TaskCheckpoint],
    report_checks: list[TaskCheckpoint] = (),  # type: ignore[assignment]
    requested: dict[str, list[str]],
    full: bool = False,
    removed: list[str] = (),  # type: ignore[assignment]
    with_batches: set[str] | None = None,
) -> MergePlan:
    """Validate checkpoints (§2.2 "校验范围") and plan the mirror / acknowledgement writes."""
    plan = MergePlan()
    seen: set[str] = set()
    owners = {rid: ptid for ptid, ids in requested.items() for rid in ids}
    for cp, assigned in [*((c, True) for c in items), *((c, None) for c in report_checks)]:
        ptid = cp.task.task_id
        if ptid in seen:
            raise PlatformProtocolError(f"任务 {ptid} 在同一响应中出现多次")
        seen.add(ptid)
        asked = set(requested.get(ptid, []))
        checked = set(cp.checked_report_ids)
        accepted = set(cp.accepted_report_ids)
        if checked != asked:
            raise PlatformProtocolError(f"任务 {ptid} 的上报确认范围与查询不一致")
        if not accepted <= checked or any(owners.get(rid) != ptid for rid in accepted):
            raise PlatformProtocolError(f"任务 {ptid} 的已接收上报不属于本次查询")
        row = existing.get(ptid)
        if row is not None and cp.task.revision < row["remote_revision"]:
            raise StaleCheckpoint(ptid)
        if row is not None and cp.task.revision == row["remote_revision"]:
            if _content(cp.task) != _row_content(row):
                raise PlatformProtocolError(f"任务 {ptid} 同一版本 ({cp.task.revision}) 的内容不一致")
            content_changed = False
        else:
            content_changed = True
        if row is None:
            if assigned is None:
                continue  # report-only check for a task we never mirrored: nothing to confirm either
            local_id = f"tk_{uuid.uuid4().hex[:12]}"
            plan.upserts.append(TaskUpsert(local_id=local_id, new=True, task=cp.task, assigned=True))
            plan.changed_task_ids.add(local_id)
        else:
            reassigned = assigned is True and not row["assigned"]
            if content_changed or reassigned:
                plan.upserts.append(TaskUpsert(local_id=row["id"], new=False, task=cp.task, assigned=assigned))
                plan.changed_task_ids.add(row["id"])
            if accepted:
                plan.changed_task_ids.add(row["id"])
        plan.acked_report_ids.extend(sorted(accepted))

    missing = sorted(set(requested) - seen)
    if missing:
        raise PlatformProtocolError(f"平台响应缺少任务 {', '.join(missing)} 的上报确认")

    gone: set[str] = set(removed)
    if full:
        listed = {cp.task.task_id for cp in items}
        gone |= {ptid for ptid, row in existing.items() if row["assigned"] and ptid not in listed}
    gone -= {cp.task.task_id for cp in items}
    keep = with_batches or set()
    for ptid in sorted(gone):
        row = existing.get(ptid)
        if row is None or not row["assigned"]:
            continue
        (plan.unassign_ids if row["id"] in keep else plan.delete_ids).append(row["id"])
        plan.changed_task_ids.add(row["id"])
    return plan


class TaskSync:
    """Periodic / manual / post-startup sync with request coalescing (tasks.md §5.1)."""

    def __init__(self, service: TaskService) -> None:
        self._svc = service
        raw = service.store.get_setting(SYNC_SETTING, {}) or {}
        self.state: dict[str, Any] = {
            "state": raw.get("state") or "syncing",
            "cursor": raw.get("cursor"),
            "last_success_at": raw.get("last_success_at"),
            "last_error": raw.get("last_error") or "",
            "last_attempt_at": raw.get("last_attempt_at"),
        }
        self.running = False
        self._wake = asyncio.Event()
        self._last_started: float | None = None
        self._current: asyncio.Task[None] | None = None

    # -- state ----------------------------------------------------------------------

    def _set(self, persist: bool = True, **fields: Any) -> None:
        self.state.update(fields)
        if persist:
            self._svc.store.set_setting(SYNC_SETTING, dict(self.state))
        self._svc.changed()

    # -- triggers -------------------------------------------------------------------

    def request(self) -> None:
        """Manual sync: coalesced with a running sync and with any sync started in the last min-gap window."""
        loop = asyncio.get_running_loop()
        if self.running:
            return
        if self._last_started is not None and loop.time() - self._last_started < self._svc.config.tasks_sync_min_gap_s:
            return
        self.start_now()

    def start_now(self) -> asyncio.Task[None]:
        if self._current is None or self._current.done():
            self._current = asyncio.create_task(self.run_once(), name="rp-task-sync")
        return self._current

    async def loop(self) -> None:
        interval = self._svc.config.tasks_sync_interval_s
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                await self.start_now()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("任务同步异常")

    # -- one sync ---------------------------------------------------------------------

    async def run_once(self) -> None:
        svc = self._svc
        if self.running:
            return
        self.running = True
        self._last_started = asyncio.get_running_loop().time()
        try:
            async with svc.platform_lock:
                await self._run_locked()
        except asyncio.CancelledError:
            if self.state.get("state") == "syncing":
                self._set(state="error", last_error="同步被中断")
            raise
        except Exception as exc:
            logger.exception("任务同步异常")
            self._fail("error", exc, "任务同步出现异常")
        finally:
            self.running = False
            svc.changed()

    async def _run_locked(self) -> None:
        svc = self._svc
        session = svc.session
        now_iso = utc_iso(svc.now())
        self._set(persist=False, state="syncing", last_attempt_at=now_iso)
        try:
            await asyncio.wait_for(session.refresh(), timeout=svc.config.platform_timeout_s)
        except (PlatformUnavailable, asyncio.TimeoutError, OSError) as exc:
            return self._fail("offline", exc, "任务平台无法连接")
        except PlatformError as exc:
            return self._fail("error", exc, "任务平台返回的账号信息无法识别")
        if not session.can_sync:
            self._set(state="error", last_error="登录已过期" if session.state == "expired" else "未登录")
            return
        account_id = session.account_id
        assert account_id is not None
        for attempt in range(MAX_STALE_RETRIES + 1):
            requested: dict[str, list[str]] = {}
            for rep in svc.store.unresolved_reports(account_id):
                if rep["platform_task_id"]:
                    requested.setdefault(rep["platform_task_id"], []).append(rep["report_id"])
            try:
                page = await asyncio.wait_for(
                    svc.platform.list_assignments(self.state.get("cursor"), requested),
                    timeout=svc.config.platform_timeout_s,
                )
            except (PlatformUnavailable, asyncio.TimeoutError, OSError) as exc:
                return self._fail("offline", exc, "任务平台无法连接")
            except PlatformAuthError as exc:
                session.state = "expired"
                return self._fail("error", exc, "登录已过期")
            except PlatformError as exc:
                return self._fail("error", exc, "任务平台返回的数据无法识别")
            existing = svc.store.platform_task_rows(account_id)
            try:
                plan = plan_merge(
                    existing=existing,
                    items=list(page.items),
                    report_checks=list(page.report_checks),
                    requested=requested,
                    full=page.full,
                    removed=list(page.removed),
                    with_batches=svc.store.tasks_with_batches([r["id"] for r in existing.values()]),
                )
            except StaleCheckpoint as exc:
                logger.info("任务 %s 的平台响应版本较旧, 重新同步 (%d)", exc, attempt + 1)
                continue
            except PlatformProtocolError as exc:
                logger.warning("任务平台响应不符合契约, 保留本机缓存: %s", exc)
                return self._fail("error", exc, "任务平台返回的数据无法识别")
            if not svc.apply_plan(account_id, plan):
                return self._fail("error", RuntimeError("本机数据库写入失败"), "本机数据库写入失败")
            self._set(state="ok", cursor=page.cursor, last_success_at=utc_iso(svc.now()), last_error="")
            svc.store.expedite_failed_reports(account_id)
            svc.outbox.wake()
            return
        self._fail("error", RuntimeError("平台持续返回旧版本"), "任务平台持续返回旧版本数据")

    def _fail(self, state: str, exc: BaseException, fallback: str) -> None:
        message = str(exc).strip() or fallback
        if state == "offline" and "无法连接" not in message:
            message = f"{fallback} ({message})"
        self._set(state=state, last_error=message)
