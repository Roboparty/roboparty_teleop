"""B9 long-job engine (backend/docs/data.md §5.1–5.3).

Jobs are parent + per-recording items, executed item by item; one failing item never stops the rest.
Items run in lanes: `local` (transfer, replay_build, cleanup — they share `.transfer.lock` and the
robot SSH link, so they are serialised) and `smooth` (reads raw/ only). An item whose precondition
is not met (recording gate, robot offline, external lock) waits without blocking other lanes.
State changes persist to B10; on startup every unfinished item becomes `interrupted`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import threading
from typing import Any, Protocol
import uuid

from ..contracts.data import JobItemView, JobView, NoticeItemView, NoticeView
from ..library import fmt
from ..library.errors import DataError
from ..library.rules import ACTIVE_JOB_STATES, JobRef
from ..library.service import JobsView
from ..store.records import DataRecords

logger = logging.getLogger(__name__)

TERMINAL = frozenset({"succeeded", "failed", "interrupted", "cancelled"})
LANES = {"transfer": "local", "replay_build": "local", "cleanup": "local", "smooth": "smooth"}
TICK_S = 0.25
KEEP_FINISHED = 40


class ItemFailed(Exception):
    """An item ended badly; `state` is failed / interrupted / cancelled."""

    def __init__(self, state: str, problem: str, next_step: str = "", *, code: str = "JOB_FAILED", stage_text: str | None = None) -> None:
        super().__init__(problem)
        self.state = state
        self.code = code
        self.problem = problem
        self.next_step = next_step
        self.stage_text = stage_text


class RetryLater(Exception):
    """The item could not start (e.g. `.transfer.lock` held by `./record`); put it back to waiting."""

    def __init__(self, stage_text: str, delay_s: float = 3.0) -> None:
        super().__init__(stage_text)
        self.stage_text = stage_text
        self.delay_s = delay_s


@dataclass
class JobItem:
    session_id: str
    state: str = "queued"
    stage_text: str = "排队中"
    progress: float | None = 0.0
    error: dict[str, Any] | None = None
    resumable: bool = False
    not_before: float = 0.0


@dataclass
class Job:
    id: str
    kind: str
    items: list[JobItem]
    options: dict[str, Any] = field(default_factory=dict)
    state: str = "queued"
    created_at: int = field(default_factory=fmt.ms_now)
    finished_at: int | None = None
    batch: bool = False

    def item(self, session_id: str) -> JobItem | None:
        return next((i for i in self.items if i.session_id == session_id), None)


class ItemHandle:
    """Given to a runner for one item: progress reporting and cooperative cancellation."""

    def __init__(self, job: Job, item: JobItem) -> None:
        self.job = job
        self.item = item
        self.cancel_event = threading.Event()
        self.on_cancel: Callable[[], None] | None = None

    def update(self, stage_text: str, progress: float | None = None) -> None:
        self.item.stage_text = stage_text
        if progress is not None:
            self.item.progress = max(0.0, min(1.0, progress))

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()
        if self.on_cancel is not None:
            try:
                self.on_cancel()
            except Exception:
                logger.exception("取消任务失败")


class Runner(Protocol):
    kind: str

    def wait_reason(self, job: Job, item: JobItem) -> str | None: ...

    async def run(self, handle: ItemHandle) -> str | None: ...

    def cancelled_state(self) -> str: ...


class JobEngine(JobsView):
    def __init__(self, records: DataRecords, *, on_change: Callable[[], None]) -> None:
        self.records = records
        self.on_change = on_change
        self.runners: dict[str, Runner] = {}
        self.jobs: list[Job] = []
        self._notices: list[NoticeView] = []
        self._running: dict[str, tuple[asyncio.Task[None], ItemHandle]] = {}
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self.on_item_done: Callable[[Job, JobItem], None] = lambda job, item: None

    # -- lifecycle --------------------------------------------------------------------

    def recover(self) -> None:
        """Load recent jobs; anything unfinished from a previous process is interrupted (data.md §5.1)."""
        for doc in reversed(self.records.load_jobs(KEEP_FINISHED)):
            items = [JobItem(
                session_id=i["session_id"], state=i["state"], stage_text=i["stage_text"] or "",
                progress=i["progress"], error=i["error"], resumable=i["resumable"],
            ) for i in doc["items"]]
            job = Job(
                id=doc["id"], kind=doc["kind"], items=items, options=doc["options"], state=doc["state"],
                created_at=fmt.iso_to_ms(doc["created_at"]) or fmt.ms_now(),
                finished_at=fmt.iso_to_ms(doc["finished_at"]), batch=len(items) > 1,
            )
            changed = False
            for item in items:
                if item.state not in TERMINAL:
                    item.state = "interrupted"
                    item.stage_text = "已中断"
                    item.resumable = job.kind == "transfer"
                    item.error = {"code": "BACKEND_RESTARTED", "object": item.session_id,
                                  "problem": "后端重启, 任务已中断", "next_step": "点击\"继续\"续传" if job.kind == "transfer" else "重新发起"}
                    changed = True
            if changed:
                self._finalize(job, notify=False)
            self.jobs.append(job)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="rp-data-jobs")

    async def stop(self) -> None:
        for _task, handle in list(self._running.values()):
            handle.cancel()
        if self._running:
            await asyncio.gather(*(t for t, _ in self._running.values()), return_exceptions=True)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for job in self.jobs:
            if job.state not in TERMINAL:
                for item in job.items:
                    if item.state not in TERMINAL:
                        item.state = "interrupted"
                        item.stage_text = "已中断"
                        item.resumable = job.kind == "transfer"
                self._finalize(job, notify=False)

    # -- JobsView ---------------------------------------------------------------------

    def index(self, exclude_job: str | None = None) -> dict[str, JobRef]:
        out: dict[str, JobRef] = {}
        for job in self.jobs:
            if job.id == exclude_job or job.state in TERMINAL:
                continue
            plan_items = {i["session_id"]: i for i in (job.options.get("plan") or {}).get("items", [])}
            for item in job.items:
                if item.state not in ACTIVE_JOB_STATES:
                    continue
                source = (plan_items.get(item.session_id) or {}).get("source_session_id") or item.session_id
                out[source] = JobRef(
                    job_id=job.id, kind=job.kind, state=item.state, stage_text=item.stage_text,
                    progress=item.progress if item.state == "running" else None, options=job.options,
                )
        return out

    def active_transfers(self) -> frozenset[str]:
        return frozenset(
            i.session_id for j in self.jobs if j.kind == "transfer" for i in j.items if i.state in ACTIVE_JOB_STATES
        )

    def active_count(self) -> int:
        return sum(1 for j in self.jobs if j.state not in TERMINAL)

    def notices(self) -> list[NoticeView]:
        return list(self._notices)

    # -- API --------------------------------------------------------------------------------

    def create(self, kind: str, targets: list[str], options: dict[str, Any] | None = None) -> Job:
        job = Job(
            id=f"job_{uuid.uuid4().hex[:10]}", kind=kind, items=[JobItem(session_id=t) for t in targets],
            options=dict(options or {}), batch=len(targets) > 1 or bool((options or {}).get("batch")),
        )
        self.jobs.append(job)
        self._trim()
        self._persist(job)
        self._changed()
        return job

    def get(self, job_id: str) -> Job | None:
        return next((j for j in self.jobs if j.id == job_id), None)

    def view(self, job: Job) -> JobView:
        return JobView(
            id=job.id, kind=job.kind, state=job.state, created_at=job.created_at, finished_at=job.finished_at,  # type: ignore[arg-type]
            batch=job.batch,
            items=[JobItemView(session_id=i.session_id, state=i.state, stage_text=i.stage_text,  # type: ignore[arg-type]
                               progress=i.progress, error=i.error) for i in job.items],
        )

    def cancel_session(self, session_id: str) -> None:
        for job in self.jobs:
            if job.state in TERMINAL:
                continue
            item = job.item(session_id)
            if item is not None and item.state not in TERMINAL:
                self._cancel_item(job, item)
                return
        raise DataError(409, "NOT_CANCELLABLE", session_id, "任务已结束或不可取消", "刷新列表核对")

    def cancel_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None or job.state in TERMINAL:
            raise DataError(409, "NOT_CANCELLABLE", job_id, "任务已结束或不可取消", "刷新列表核对")
        for item in job.items:
            if item.state not in TERMINAL:
                self._cancel_item(job, item)

    def _cancel_item(self, job: Job, item: JobItem) -> None:
        running = self._running.get(f"{job.id}:{item.session_id}")
        if job.kind == "cleanup" and running is not None:
            raise DataError(409, "NOT_CANCELLABLE", item.session_id, "清理正在删除该项, 只能在段与段之间取消", "等待该项完成")
        if running is not None:
            running[1].cancel()
            return
        item.state = "cancelled"
        item.stage_text = "已取消"
        if all(i.state in TERMINAL for i in job.items):
            self._finalize(job)
        else:
            self._persist(job)
        self._changed()

    def resume(self, job_id: str) -> Job:
        job = self.get(job_id)
        if job is None:
            raise DataError(404, "NOT_FOUND", job_id, "任务不存在", "刷新列表")
        if job.state not in ("failed", "interrupted"):
            raise DataError(409, "NOT_RESUMABLE", job_id, "只有失败或中断的任务可以继续", "刷新列表核对")
        if job.kind == "cleanup":
            raise DataError(409, "NOT_RESUMABLE", job_id, "清理计划已失效, 不能续跑", "重新生成清理计划")
        for item in job.items:
            if item.state in ("failed", "interrupted"):
                item.state, item.stage_text, item.error, item.progress = "queued", "排队中", None, 0.0
        job.state, job.finished_at = "queued", None
        self._notices = [n for n in self._notices if n.job_id != job.id]
        self._persist(job)
        self._changed()
        return job

    def dismiss_notice(self, notice_id: str) -> None:
        self._notices = [n for n in self._notices if n.id != notice_id]
        self._changed()

    def take_notice(self, notice_id: str) -> NoticeView | None:
        notice = next((n for n in self._notices if n.id == notice_id), None)
        if notice is not None:
            self._notices.remove(notice)
        return notice

    # -- scheduler -----------------------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            try:
                self._schedule()
            except Exception:
                logger.exception("任务调度失败")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=TICK_S)
            except asyncio.TimeoutError:
                pass

    def wake(self) -> None:
        self._wake.set()

    def _schedule(self) -> None:
        busy = {LANES[self._job_of(key).kind] for key in self._running if self._job_of(key) is not None}
        loop = asyncio.get_running_loop()
        for job in self.jobs:
            if job.state in TERMINAL:
                continue
            runner = self.runners.get(job.kind)
            if runner is None:
                continue
            lane = LANES[job.kind]
            for item in job.items:
                if item.state not in ("queued", "waiting"):
                    continue
                if lane in busy:
                    break
                if item.not_before > loop.time():
                    break
                reason = runner.wait_reason(job, item)
                if reason:
                    if item.state != "waiting" or item.stage_text != reason:
                        item.state, item.stage_text = "waiting", reason
                        self._persist(job)
                        self._changed()
                    break
                self._start(job, item, runner)
                busy.add(lane)
                break

    def _job_of(self, key: str) -> Job | None:
        return self.get(key.split(":", 1)[0])

    def _start(self, job: Job, item: JobItem, runner: Runner) -> None:
        handle = ItemHandle(job, item)
        item.state, item.error, item.not_before = "running", None, 0.0
        if job.state != "running":
            job.state = "running"
        self._persist(job)
        self._changed()
        key = f"{job.id}:{item.session_id}"
        task = asyncio.create_task(self._run_item(job, item, runner, handle), name=f"rp-job-{key}")
        self._running[key] = (task, handle)

    async def _run_item(self, job: Job, item: JobItem, runner: Runner, handle: ItemHandle) -> None:
        key = f"{job.id}:{item.session_id}"
        try:
            text = await runner.run(handle)
            if handle.cancelled:
                raise ItemFailed(runner.cancelled_state(), "已取消", "")
            item.state, item.stage_text, item.progress = "succeeded", text or "完成", 1.0
        except RetryLater as retry:
            item.state, item.stage_text = "waiting", retry.stage_text
            item.not_before = asyncio.get_running_loop().time() + retry.delay_s
        except ItemFailed as exc:
            item.state = exc.state
            item.stage_text = exc.stage_text or {"cancelled": "已取消", "interrupted": "已中断"}.get(exc.state, "失败")
            item.resumable = job.kind == "transfer" and exc.state in ("failed", "interrupted")
            item.error = {"code": exc.code, "object": item.session_id, "problem": exc.problem, "next_step": exc.next_step}
        except asyncio.CancelledError:
            item.state, item.stage_text = "interrupted", "已中断"
            raise
        except Exception as exc:  # A runner bug must not wedge the queue.
            logger.exception("任务执行异常: %s", key)
            item.state, item.stage_text = "failed", "失败"
            item.error = {"code": "JOB_FAILED", "object": item.session_id, "problem": str(exc) or exc.__class__.__name__,
                          "next_step": "查看后端日志后重试"}
        finally:
            self._running.pop(key, None)
            if item.state in TERMINAL:
                try:
                    self.on_item_done(job, item)
                except Exception:
                    logger.exception("任务完成回调失败")
            if all(i.state in TERMINAL for i in job.items):
                self._finalize(job)
            else:
                self._persist(job)
            self._changed()

    def _finalize(self, job: Job, *, notify: bool = True) -> None:
        items = job.items
        ok = sum(1 for i in items if i.state == "succeeded")
        bad = [i for i in items if i.state in ("failed", "interrupted")]
        if bad:
            job.state = "failed" if any(i.state == "failed" for i in items) else "interrupted"
        else:
            job.state = "succeeded" if ok else "cancelled"
        job.finished_at = job.finished_at or fmt.ms_now()
        self._persist(job)
        if notify and ((job.kind == "transfer" and job.batch) or job.kind == "cleanup"):
            self._notices = [n for n in self._notices if n.job_id != job.id]
            self._notices.append(NoticeView(
                id=f"n_{job.id}", job_id=job.id, kind=job.kind, succeeded=ok,  # type: ignore[arg-type]
                cancelled=sum(1 for i in items if i.state == "cancelled"),
                failed=[NoticeItemView(session_id=i.session_id, reason=(i.error or {}).get("problem") or i.stage_text,
                                       next_step=(i.error or {}).get("next_step") or "") for i in bad],
                skipped=[NoticeItemView(**s) for s in job.options.get("skipped") or []],
            ))

    def _persist(self, job: Job) -> None:
        try:
            self.records.save_job({
                "id": job.id, "kind": job.kind, "state": job.state,
                "options": {k: v for k, v in job.options.items() if k != "plan_runtime"},
                "items": [i.__dict__ for i in job.items],
                "finished_at": fmt.ms_to_iso(job.finished_at),
            })
        except Exception:
            logger.exception("任务状态写库失败")

    def _changed(self) -> None:
        self._wake.set()
        self.on_change()

    def _trim(self) -> None:
        finished = [j for j in self.jobs if j.state in TERMINAL]
        for job in finished[:-KEEP_FINISHED]:
            self.jobs.remove(job)
