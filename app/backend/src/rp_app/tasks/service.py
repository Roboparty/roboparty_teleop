"""B11 facade (tasks.md §1.2): the one interface B1 routes and B6 orchestration use for tasks."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
import logging
from typing import TYPE_CHECKING, Any

from ..contracts import (
    TaskDetailView,
    TaskListView,
    TaskOptionView,
    TaskReportRetryView,
    TaskSyncResultView,
    TaskTabCountsView,
    TaskCountsView,
    TasksSummaryView,
    WizardTaskProgressView,
)
from ..platform.local import LOCAL_ADMIN_TASK_ID, LocalAdminTaskPlatform
from ..workflow.models import WorkflowError
from . import views
from .identity import AccountSession
from .reports import ReportOutbox, build_report, valid_segments
from .sync import MergePlan, TaskSync
from .views import CurrentBatch, utc_iso

if TYPE_CHECKING:
    from ..config import AppConfig
    from ..platform import TaskPlatform
    from ..store.database import AppStore
    from ..workflow.engine import CaptureWorkflowEngine

logger = logging.getLogger(__name__)

TASK_META_KEYS = ("instruction", "scene", "hands", "max_sec")
STOP_WAIT_S = 3.0
MAX_RETRY_RECEIPTS = 128


class TaskService:
    """Owns the account session, mirror sync, report outbox and every task view model."""

    def __init__(
        self,
        config: AppConfig,
        store: AppStore,
        platform: TaskPlatform,
        *,
        on_change: Callable[[], None],
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.platform = platform
        self._on_change = on_change
        self._now_fn = now_fn or (lambda: datetime.now().astimezone())
        self.session = AccountSession(store, platform, station_id=config.station_id)
        self.session.restore()
        self.platform_lock = asyncio.Lock()
        self.sync = TaskSync(self)
        self.outbox = ReportOutbox(self)
        self.initial_sync_done = False
        self._engine: CaptureWorkflowEngine | None = None
        self._data_rev = 0
        self._view_rev = 0
        self._fingerprint: tuple[Any, ...] | None = None
        self._background: list[asyncio.Task[None]] = []
        self._retry_receipts: OrderedDict[str, TaskReportRetryView] = OrderedDict()

    # -- wiring -------------------------------------------------------------------------

    def bind_engine(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    def now(self) -> datetime:
        return self._now_fn()

    def changed(self) -> None:
        """Mirror, report, sync or account state changed: bump the data revision and repaint."""
        self._data_rev += 1
        self._on_change()

    async def start(self) -> None:
        self.store.reset_sending_reports()
        ensure = getattr(self.platform, "ensure_fixture", None)
        if callable(ensure):
            try:
                await asyncio.to_thread(ensure)
            except OSError:
                logger.warning("无法写入模拟平台夹具", exc_info=True)
        first = self.sync.start_now()
        self._background = [
            asyncio.create_task(self._after_first_sync(first), name="rp-task-first-sync"),
            asyncio.create_task(self.sync.loop(), name="rp-task-sync-loop"),
            asyncio.create_task(self.outbox.loop(), name="rp-task-report-loop"),
        ]
        # Startup never depends on the network: wait briefly so a local platform answers before
        # the first page load, then continue in the background.
        try:
            await asyncio.wait_for(asyncio.shield(first), timeout=self.config.tasks_startup_sync_wait_s)
        except asyncio.TimeoutError:
            logger.info("任务平台首次同步未在 %.1fs 内完成, 先使用本机缓存", self.config.tasks_startup_sync_wait_s)
        except Exception:
            logger.warning("任务平台首次同步失败", exc_info=True)

    async def _after_first_sync(self, first: asyncio.Task[None]) -> None:
        try:
            await first
        except Exception:
            pass
        finally:
            self.initial_sync_done = True
            self.outbox.wake()

    async def stop(self) -> None:
        tasks, self._background = self._background, []
        current = getattr(self.sync, "_current", None)
        if current is not None and not current.done():
            tasks.append(current)
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=STOP_WAIT_S)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    logger.warning("任务模块后台任务异常退出: %r", task.exception())

    # -- B6 state seen by B11 ----------------------------------------------------------------

    def current_batch(self) -> CurrentBatch | None:
        engine = self._engine
        if engine is None or not engine.state.batch.batch:
            return None
        b = engine.state.batch.batch
        return CurrentBatch(
            id=b["id"],
            name=b["name"],
            state=b["state"],
            task_id=b.get("task_id"),
            trial=bool(b.get("trial")),
            valid=engine.state.batch.done_count(),
            code=b.get("task"),
            started_at=b.get("started_at"),
            wearer=b.get("wearer") or engine.state.batch.last_wearer,
        )

    # -- rows -----------------------------------------------------------------------------------

    def _rows(self) -> list[dict[str, Any]]:
        if self.session.state == "signed_out":
            return []
        rows = self.store.task_progress_rows(self.session.account_id)
        if isinstance(self.platform, LocalAdminTaskPlatform):
            # Preserve historical rows and batches, but expose only admin's experience task.
            rows = [r for r in rows if r["account_id"] == "admin" and r["platform_task_id"] == LOCAL_ADMIN_TASK_ID]
        return rows

    def _row(self, task_id: str) -> dict[str, Any] | None:
        if not task_id or self.session.state == "signed_out":
            return None
        row = self.store.task_progress_row(task_id)
        if row is None:
            return None
        if isinstance(self.platform, LocalAdminTaskPlatform) and (
            row["account_id"] != "admin" or row["platform_task_id"] != LOCAL_ADMIN_TASK_ID
        ):
            return None
        if row["source"] == "local":
            return row if row["active"] else None
        return row if row["account_id"] == self.session.account_id else None

    def _cards(self, batch: CurrentBatch | None) -> tuple[list[Any], dict[str, dict[str, Any]]]:
        now = self.now()
        rows = self._rows()
        cards = [views.card_for(r, batch, now, due_soon_days=self.config.tasks_due_soon_days) for r in rows]
        return cards, {r["id"]: r for r in rows}

    # -- views ----------------------------------------------------------------------------------

    def sync_view(self):  # -> SyncView
        view = views.sync_view(
            self.sync.state,
            self.session.state,
            self.now(),
            stale_after_s=self.config.tasks_stale_after_s,
            interval_s=self.config.tasks_sync_interval_s,
        )
        if isinstance(self.platform, LocalAdminTaskPlatform) and view.state == "ok":
            view = view.model_copy(update={
                "title": "本地管理员任务与进度保存在本机。首次点击同步创建唯一的两段体验任务，后续同步保留进度。",
            })
        return view

    def list_view(self) -> TaskListView:
        batch = self.current_batch()
        cards, rows = self._cards(batch)
        order = views.order_for(cards, rows)
        return TaskListView(
            items=cards,
            order=order,
            counts=TaskTabCountsView(todo=len(order.todo), done=len(order.done), all=len(order.all)),
            sync=self.sync_view(),
            account=self.session.view(),
            rev=self._view_rev,
        )

    def detail_view(self, task_id: str, *, is_operator: bool) -> TaskDetailView | None:
        row = self._row(task_id)
        if row is None:
            return None
        detail = views.detail_for(
            row,
            self.store.task_batch_rows(task_id),
            self.current_batch(),
            self.now(),
            is_operator=is_operator,
            sync=self.sync_view(),
            due_soon_days=self.config.tasks_due_soon_days,
        )
        if isinstance(self.platform, LocalAdminTaskPlatform):
            detail = detail.model_copy(update={
                "progress_labels": detail.progress_labels.model_copy(update={
                    "platform": "本机已结算", "pending": "本机待结算",
                }),
                "progress_help": "本地体验任务的进度保存在本机，批次结束后自动结算。",
            })
        return detail

    def summary_view(self, *, mode: str, operator_holder: str | None) -> TasksSummaryView:
        batch = self.current_batch()
        cards, rows = self._cards(batch)
        todo = [c for c in cards if c.tab == "todo"]

        def flagged(flag: str) -> int:
            return sum(1 for c in cards if any(f.id == flag for f in c.flags))
        platform_rows = [r for r in rows.values() if r["source"] == "platform"]
        queued = sum(r["n_queued"] + r["n_failed"] + r["n_rejected"] for r in platform_rows)
        issue = any(r["n_failed"] or r["n_rejected"] for r in platform_rows)
        sync = self.sync_view()
        home = "capture" if (batch is not None and batch.started) or mode in ("capturing", "saving", "review") else "tasks"
        current_task_id = batch.task_id if batch is not None and batch.task_id and not batch.trial else None
        fingerprint = (
            self._data_rev,
            sync.state,
            sync.text,
            self.session.state,
            batch and (batch.id, batch.state, batch.task_id, batch.trial, batch.valid, batch.code),
            operator_holder,
        )
        if fingerprint != self._fingerprint:
            self._fingerprint = fingerprint
            self._view_rev += 1
        return TasksSummaryView(
            account=self.session.view(),
            sync=sync,
            counts=TaskCountsView(
                todo=len(todo),
                due_soon=flagged("due_soon"),
                overdue=flagged("overdue"),
                report_tasks=flagged("report"),
                pending_reports=queued,
                report_issue=issue,
            ),
            current_task_id=current_task_id,
            home=home,  # type: ignore[arg-type]
            rev=self._view_rev,
        )

    def capture_options(self) -> list[TaskOptionView]:
        """Batchbar task menu: this account's selectable tasks in task-page order (tasks.md §8.1)."""
        batch = self.current_batch()
        cards, rows = self._cards(batch)
        by_id = {c.id: c for c in cards}
        out: list[TaskOptionView] = []
        for task_id in views.order_for(cards, rows).todo:
            card = by_id[task_id]
            if card.status.id not in ("not_started", "in_progress"):
                continue
            out.append(TaskOptionView(
                id=card.id,
                name=card.code,
                title=card.title,
                source=card.source,
                done=card.progress.settled,
                target=card.target,
            ))
        return out

    def task_info(self, task_id: str | None) -> dict[str, Any] | None:
        """Row + §2.2 progress + status for one visible task, as B6 consumes it."""
        if not task_id:
            return None
        row = self._row(task_id)
        if row is None:
            return None
        batch = self.current_batch()
        progress = views.progress_for(row, batch)
        status = views.status_for(row, progress)
        return {
            "id": row["id"],
            "source": row["source"],
            "platform_task_id": row["platform_task_id"],
            "code": row["code"],
            "name": row["code"],
            "title": row["title"],
            "target": int(row["target"]),
            "settled": progress.settled,
            "done": progress.settled,
            "remaining_settled": max(0, int(row["target"]) - progress.settled),
            "status": status.id,
            "status_label": status.label,
            "requirements": dict(row.get("requirements") or {}),
            "instruction": row.get("instruction") or "",
            "revision": int(row["remote_revision"]),
            "assigned": row["assigned"],
            "_row": row,
            "_status": status,
        }

    def selection_problem(self, task_id: str | None) -> tuple[str, str, int] | None:
        """§2.4 rows 2-4 plus sign-in, shared by the primary button and the `task_select` guard."""
        if self.session.state == "signed_out":
            return ("NOT_SIGNED_IN", "未登录, 无法获取任务. 可以先体验一段.", 409)
        info = self.task_info(task_id)
        return views.selection_block(info["_row"] if info else None, info["_status"] if info else None)

    def check_selectable(self, task_id: str) -> dict[str, Any]:
        problem = self.selection_problem(task_id)
        if problem is not None:
            code, text, status = problem
            raise WorkflowError(code, "任务", text, "请回到任务页查看最新的任务状态.", status_code=status)
        info = self.task_info(task_id)
        assert info is not None
        return info

    @staticmethod
    def device_block(info: dict[str, Any] | None, device: str | None) -> str | None:
        """Hard limit (capture/design §7.2): the task's required input device must be the selected one."""
        if not info:
            return None
        required = (info.get("requirements") or {}).get("device")
        if not required or not device or required == device:
            return None
        labels = views.DEVICE_LABELS
        return (
            f"该任务要求使用 {labels.get(required, required)}, 当前选择的是 {labels.get(device, device)}. "
            "请在准备清单更换输入设备."
        )

    # -- batch close (§6.1) -------------------------------------------------------------------------

    def prepare_batch_report(self, batch: dict[str, Any]) -> dict[str, Any] | None:
        """Build (never write or send) the report for a closing batch; None for trial / local / unbound."""
        if batch.get("trial") or not batch.get("task_id"):
            return None
        existing = self.store.get_batch_report(batch["id"])
        if existing is not None:
            return {**existing, "payload": existing["payload"]}  # a retried close reuses the original report
        row = self.store.task_progress_row(batch["task_id"])
        if row is None or row["source"] != "platform" or not row["platform_task_id"]:
            return None
        return build_report(
            batch=batch,
            task=row,
            account_id=row["account_id"],
            station_id=self.session.station_id,
            created_at=utc_iso(self.now()),
        )

    def wizard_progress(self, batch: dict[str, Any]) -> WizardTaskProgressView | None:
        if batch.get("trial") or not batch.get("task_id"):
            return None
        info = self.task_info(batch["task_id"])
        if info is None:
            return None
        added = len(valid_segments(batch))
        done = min(info["target"], info["settled"] + added)
        offline = self.sync.state.get("state") in ("offline", "error") and info["source"] == "platform"
        text = f"任务进度: 本批次 +{added} 段, 累计 {done} / {info['target']} 段."
        if isinstance(self.platform, LocalAdminTaskPlatform):
            text += " 将自动在本机结算."
        elif info["source"] == "platform":
            text += " 离线, 恢复网络后自动上报." if offline else " 将自动上报任务平台."
        return WizardTaskProgressView(added=added, done=done, target=info["target"], offline=offline, text=text)

    def on_batch_closed(self, status: str) -> None:
        self.changed()
        if status == "committed":
            self.outbox.wake()

    # -- merge ----------------------------------------------------------------------------------------

    def apply_plan(self, account_id: str, plan: MergePlan) -> bool:
        """Commit one checkpoint merge, then let B6 refresh / unbind the draft batch (§5.2)."""
        if not plan.empty:
            status = self.store.apply_task_merge(
                account_id,
                upserts=plan.upserts,
                unassign_ids=plan.unassign_ids,
                delete_ids=plan.delete_ids,
                acked_report_ids=plan.acked_report_ids,
                now_iso=utc_iso(self.now()),
            )
            if status == "rejected":
                logger.error("任务镜像写入被拒绝 (数据库写缓冲已满)")
                return False
        engine = self._engine
        batch = self.current_batch()
        if engine is not None and batch is not None and batch.task_id and batch.task_id in plan.changed_task_ids:
            engine.batch.reconcile_bound_task()
            engine.notify_change()
        self.changed()
        return True

    # -- commands ---------------------------------------------------------------------------------------

    async def request_sync(self) -> TaskSyncResultView:
        if isinstance(self.platform, LocalAdminTaskPlatform):
            # Startup/periodic sync reads only. Explicit sync provisions the experience task,
            # then bypasses the manual-sync cooldown so the first click always displays it.
            async with self.platform_lock:
                await asyncio.to_thread(self.platform.ensure_demo_task)
            await self.sync.start_now()
        else:
            self.sync.request()
        return TaskSyncResultView(state=self.sync_view().state, rev=self._view_rev)

    async def retry_report(self, report_id: str, command_id: str | None = None) -> TaskReportRetryView:
        if command_id and (cached := self._retry_receipts.get(command_id)):
            return cached
        row = self.store.get_report(report_id)
        if row is None or row["account_id"] != self.session.account_id:
            raise WorkflowError("REPORT_NOT_FOUND", "批次上报", "找不到该批次的上报记录.", status_code=404)
        if not await self.outbox.retry(report_id):
            raise WorkflowError(
                "REPORT_NOT_RETRYABLE", "批次上报", "只有被平台拒收的批次可以重新上报.",
                "请等待自动上报完成.", status_code=409,
            )
        receipt = TaskReportRetryView(report_id=report_id, state="pending", rev=self._view_rev)
        if command_id:
            self._retry_receipts[command_id] = receipt
            while len(self._retry_receipts) > MAX_RETRY_RECEIPTS:
                self._retry_receipts.popitem(last=False)
        return receipt

    def requirements_meta(self, info: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Batch metadata a task prescribes, and which keys that locks (precheck shows "来自任务")."""
        req = info.get("requirements") or {}
        values = {
            "instruction": info.get("instruction") or None,
            "scene": req.get("scene") or None,
            "hands": req.get("hands") or None,
            "max_sec": req.get("max_sec") or None,
        }
        locked = [k for k in TASK_META_KEYS if values[k] not in (None, "")]
        return {k: values[k] for k in locked}, locked
