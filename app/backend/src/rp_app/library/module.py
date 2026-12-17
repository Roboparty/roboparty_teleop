"""Assembly of the data module (B7 + B8 + B9 + B4 data side) inside the single-process runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..contracts.data import DataCommandResult, NoticeItemView
from ..jobs.cleanup import CleanupService
from ..jobs.engine import Job, JobEngine, JobItem
from ..jobs.runners import ReplayBuildRunner, SmoothRunner, TransferRunner, derived_name
from ..qc.service import QcService
from ..qc.viewer import ViewerManager
from ..robotlink.recordings_ssh import RemoteRecordings, make_channel_factory
from ..store.database import AppStore
from .errors import DataError, invalid
from .rules import legacy_reason, transfer_block
from .service import DataLibrary, LiveRecording
from .validate import validate_smooth

logger = logging.getLogger(__name__)
PUBLISH_INTERVAL_S = 0.3


class DataModule:
    def __init__(
        self,
        config: AppConfig,
        store: AppStore,
        *,
        live: Callable[[], LiveRecording],
        board_free_gb: Callable[[], float | None],
        publish: Callable[[], None],
        fast: bool = False,
    ) -> None:
        self.config = config
        self.mock = config.mock_mode
        self._publish = publish
        self._dirty = False
        self._publisher: asyncio.Task[None] | None = None
        mock_root = Path(config.robot.remote_root) if self.mock else None
        factory, self.mock_robot = make_channel_factory(config, mock_root, fast=fast)
        self.remote = RemoteRecordings(factory, ttl_s=config.remote_list_cache_ttl_s)
        self.library = DataLibrary(config, store, self.remote, live=live, board_free_gb=board_free_gb,
                                   on_rev=self.mark_dirty, channel_factory=factory)
        # A background robot listing wakes the library refresh, which pushes a new revision if anything changed.
        self.remote.on_refreshed = self.library.wake
        self.jobs = JobEngine(store.records, on_change=self.mark_dirty)
        self.viewers = ViewerManager(config, mock=self.mock, on_change=self.mark_dirty)
        self.library.jobs = self.jobs
        self.library.viewers = self.viewers.sessions
        self.replay = ReplayBuildRunner(config, self.library, mock=self.mock, viewer_sessions=self.viewers.sessions,
                                        on_built=self._on_replay_built, step_s=0.005 if fast else 0.25)
        self.cleanup = CleanupService(config, self.library, self.jobs)
        self.qc = QcService(self.library, self.jobs, self.viewers, self.replay, mock=self.mock)
        self.jobs.runners = {
            "transfer": TransferRunner(config, self.library, self.mock_robot),
            "replay_build": self.replay,
            "smooth": SmoothRunner(config, self.library, mock=self.mock, step_s=0.005 if fast else 0.25),
            "cleanup": self.cleanup,  # type: ignore[dict-item]
        }
        self.jobs.on_item_done = self._on_item_done

    # -- lifecycle -------------------------------------------------------------------

    async def start(self) -> None:
        if self.mock:
            from . import mock_data

            try:
                await asyncio.to_thread(mock_data.seed, self.config, self.library.store)
            except Exception:
                logger.exception("生成数据页模拟录制失败")
            self.replay.mock_hints = mock_data.replay_hints()
        self.jobs.recover()
        try:
            # First snapshot (status-bar todo, data summary) must reflect the library, not zero.
            await self.library.collect()
        except Exception:
            logger.exception("首次扫描录制库失败")
        self.jobs.start()
        self.viewers.start()
        self.library.start()
        self._publisher = asyncio.create_task(self._publish_loop(), name="rp-data-publish")

    async def stop(self) -> None:
        if self._publisher is not None:
            self._publisher.cancel()
            try:
                await self._publisher
            except asyncio.CancelledError:
                pass
            self._publisher = None
        await self.jobs.stop()
        await self.viewers.stop()
        await self.library.stop()

    def mark_dirty(self) -> None:
        self._dirty = True

    async def _publish_loop(self) -> None:
        """Coalesce library and job changes into one `data` delta every 300 ms at most (data.md §2.3)."""
        while True:
            await asyncio.sleep(PUBLISH_INTERVAL_S)
            if self._dirty:
                self._dirty = False
                self.library.rev += 1
                try:
                    self._publish()
                except Exception:
                    logger.exception("推送数据页变更失败")

    def on_recording_change(self) -> None:
        self.library.poke()
        self.jobs.wake()

    # -- callbacks ---------------------------------------------------------------------

    def _on_replay_built(self, session_id: str) -> None:
        self.qc.on_rebuilt(session_id)

    def _on_item_done(self, job: Job, item: JobItem) -> None:
        if job.kind == "transfer":
            if item.state == "succeeded":
                self.library.records.append_event(item.session_id, "transfer_succeeded", {"job_id": job.id})
            self.remote.invalidate()
        self.library.verifier.invalidate(item.session_id)
        self.library.poke()

    # -- job admission (B7/B8 rules; B9 itself has none) ---------------------------------

    async def submit(self, kind: str, targets: list[str], options: dict[str, Any]) -> DataCommandResult:
        if not targets or len(set(targets)) != len(targets):
            raise DataError(400, "EMPTY_TARGETS", "任务", "未选择录制或存在重复编号", "请在列表中勾选录制")
        if kind == "transfer":
            return await self._submit_transfer(targets, batch=len(targets) > 1 or bool(options.get("batch")))
        if len(targets) != 1:
            raise DataError(400, "SINGLE_TARGET", "任务", "该任务一次只处理一段录制", "逐段发起")
        sid = targets[0]
        _c, x = await self.library.facts_for(sid)
        if not x.raw:
            raise DataError(409, "NO_RAW", sid, "本机无原始数据", "请先回传")
        if x.legacy:
            raise DataError(409, "LEGACY", sid, legacy_reason((x.session or {}).get("schema_version")), "—")
        if x.active:
            if kind == "replay_build" and x.active.kind == "replay_build":
                return DataCommandResult(job_id=x.active.job_id, accepted=1)
            raise DataError(409, "LOCKED", sid, "该段正在执行任务", "请稍后再试")
        if kind == "replay_build":
            if x.viewer_locked:
                raise DataError(409, "VIEWER_LOCK", sid, "旧回放正在使用, 无法重建缓存", "先关闭回放后重新加载")
            job = self.jobs.create("replay_build", [sid])
            return DataCommandResult(job_id=job.id, accepted=1)
        if kind == "smooth":
            sigma, gap = options.get("sigma_ms"), options.get("gap_ms")
            errors = validate_smooth(sigma, gap)
            if errors:
                raise invalid("平滑参数", errors)
            if (x.session or {}).get("status") != "saved":
                raise DataError(409, "NOT_SAVED", sid, "仅已保存 (saved) 的录制可平滑", "—")
            name = derived_name(sid, float(sigma))
            if any(d.derived_id == name and d.on_disk for d in x.src.derived) or (self.config.local_recordings_dir / "processed" / name).exists():
                raise DataError(409, "EXISTS", name, "已存在同参数派生版本", "先清理该派生或换一个 sigma", fields={"sigma": "已存在同参数派生版本"})
            job = self.jobs.create("smooth", [sid], {"sigma_ms": float(sigma), "gap_ms": float(gap)})
            return DataCommandResult(job_id=job.id, accepted=1)
        raise DataError(400, "BAD_KIND", kind, "未知的任务类型", "—")

    async def _submit_transfer(self, targets: list[str], *, batch: bool) -> DataCommandResult:
        c = await self.library.collect(refresh=True)
        ok, skipped = [], []
        for sid in targets:
            x = c.facts.get(sid)
            reason = transfer_block(x) if x else "录制不存在"
            if reason:
                skipped.append(NoticeItemView(session_id=sid, reason=reason))
            else:
                ok.append(sid)
        if not ok:
            first = skipped[0] if skipped else None
            raise DataError(
                409, "NOTHING_TO_TRANSFER", f"所选 {len(targets)} 段" if len(targets) > 1 else (first.session_id if first else "回传"),
                first.reason if first else "没有可回传的录制", "核对所选录制的状态",
                skipped=[s.model_dump() for s in skipped],
            )
        job = self.jobs.create("transfer", ok, {"skipped": [s.model_dump() for s in skipped], "batch": batch})
        return DataCommandResult(job_id=job.id, accepted=len(ok), skipped=skipped)

    async def retry_notice(self, notice_id: str) -> DataCommandResult:
        notice = self.jobs.take_notice(notice_id)
        if notice is None:
            raise DataError(404, "NOT_FOUND", "汇总", "汇总已过期", "刷新列表")
        if notice.kind != "transfer" or not notice.failed:
            raise DataError(409, "NOTHING_TO_RETRY", "汇总", "没有可重试的失败项", "—")
        return await self._submit_transfer([f.session_id for f in notice.failed], batch=True)

    async def cancel_session(self, session_id: str) -> DataCommandResult:
        self.jobs.cancel_session(session_id)
        return DataCommandResult()
