"""B7 library service (backend/docs/data.md §4): merge four sources, serve list/detail/summary, sheet & archive writes.

The library keeps no tables of its own: every call re-derives views from the robot listing (B4),
the local adapter, business records (B10) and live jobs/viewers (B9/B8). A background refresher
notices external changes (new recordings, command-line transfers) and bumps `rev` so pages reload.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import shutil
from typing import TYPE_CHECKING, Any

from ..config import AppConfig
from ..contracts.data import (
    BatchOptionView,
    DataCommandResult,
    DataSummaryView,
    RecordingDetailView,
    RecordingGateView,
    RecordingListView,
    RecordingSummaryView,
    StorageSideView,
    StorageView,
    TabCountsView,
    TodoCountsView,
)
from ..robotlink.recordings_ssh import RemoteListing, RemoteRecordings
from ..store.records import DataRecords, WriteFailed
from . import fmt, views
from .adapter import LocalSnapshot, ReplayVerifier, scan_local, valid_session_name
from .errors import DataError, invalid, not_found, write_failed
from .rules import Context, DerivedInfo, Facts, JobRef, Sources, facts
from .tools import replay_options
from .validate import validate_archive, validate_sheet

if TYPE_CHECKING:
    from ..store.database import AppStore

logger = logging.getLogger(__name__)

REFRESH_INTERVAL_S = 3.0
LOW_RATIO = 0.2
LAST_OPERATOR_KEY = "data_last_operator"
ALLOW_DURING_RECORDING_KEY = "allow_transfer_during_recording"


@dataclass(frozen=True)
class LiveRecording:
    state: str
    session_id: str
    probe_ok: bool
    was_recording: bool = False


class JobsView:
    """What the library reads from the job engine (B9); the engine sets itself here at startup."""

    def index(self, exclude_job: str | None = None) -> dict[str, JobRef]:
        return {}

    def active_transfers(self) -> frozenset[str]:
        return frozenset()

    def active_count(self) -> int:
        return 0

    def notices(self) -> list[Any]:
        return []


@dataclass(frozen=True)
class Collected:
    ctx: Context
    listing: RemoteListing
    local: LocalSnapshot
    facts: dict[str, Facts]
    order: list[str]

    def rows(self) -> list[tuple[Facts, RecordingSummaryView]]:
        return [(self.facts[sid], views.summarize(self.facts[sid], self.ctx)) for sid in self.order]


class DataLibrary:
    def __init__(
        self,
        config: AppConfig,
        store: AppStore,
        remote: RemoteRecordings,
        *,
        live: Callable[[], LiveRecording],
        board_free_gb: Callable[[], float | None],
        on_rev: Callable[[], None] = lambda: None,
        channel_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.records: DataRecords = store.records
        self.remote = remote
        self.live = live
        self.board_free_gb = board_free_gb
        self.on_rev = on_rev
        self._channel_factory = channel_factory
        self.jobs: JobsView = JobsView()
        self.viewers: Callable[[], frozenset[str]] = frozenset
        self.verifier = ReplayVerifier()
        self.options = replay_options(config.teleop_dir)
        self.rev = 1
        self._last: Collected | None = None
        self._fingerprint: Any = None
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()

    @property
    def root(self):
        return self.config.local_recordings_dir

    def remote_channel(self) -> Any:
        """rp_teleop `Remote` for robot-side plan/delete (cleanup runs it in a worker thread)."""
        if self._channel_factory is None:
            raise DataError(503, "NO_ROBOT_CHANNEL", "机器人", "未配置板端数据通道", "检查设置")
        return self._channel_factory()

    # -- lifecycle -----------------------------------------------------------------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._refresh_loop(), name="rp-data-library-refresh")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("数据页后台刷新异常退出")
            self._task = None

    def poke(self) -> None:
        """Re-check soon (e.g. after a recording finished elsewhere)."""
        self.remote.invalidate()
        self._wake.set()

    def wake(self) -> None:
        """Re-assemble now without invalidating anything (e.g. a background robot listing just arrived)."""
        self._wake.set()

    def bump(self) -> None:
        self.rev += 1
        self.on_rev()
        self._wake.set()

    async def _refresh_loop(self) -> None:
        while True:
            try:
                collected = await self.collect()
                fingerprint = self._fingerprint_of(collected)
                if fingerprint != self._fingerprint:
                    first = self._fingerprint is None
                    self._fingerprint = fingerprint
                    if not first:
                        self.rev += 1
                    self.on_rev()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("数据页后台刷新失败")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=REFRESH_INTERVAL_S)
            except asyncio.TimeoutError:
                pass

    @staticmethod
    def _fingerprint_of(c: Collected) -> Any:
        rows = []
        for x, r in c.rows():
            rows.append((
                r.session_id, r.stage, r.robot_state, r.local_state, r.local_verified, r.replay_state,
                r.qc_conclusion, r.archived, r.segment_status, r.capture_outcome, r.mark_count, len(r.derived),
                r.active_job.state if r.active_job else None, x.viewer_locked,
            ))
        return (c.listing.online, c.ctx.gate, c.ctx.live_state, tuple(rows))

    # -- collection --------------------------------------------------------------------

    def context(self, listing: RemoteListing, *, exclude_job: str | None = None) -> Context:
        live = self.live()
        allow = bool(self.store.get_setting(ALLOW_DURING_RECORDING_KEY, False))
        recording = live.state in ("recording", "saving", "starting") or (live.state == "unknown" and live.was_recording)
        return Context(
            robot_online=listing.online,
            robot_host=f"{self.config.robot.user}@{self.config.robot.host}",
            remote_root=self.config.robot.remote_root,
            local_root=self.root,
            live_state=live.state,
            live_session=live.session_id,
            probe_ok=live.probe_ok,
            gate=recording and not allow,
            jobs=self.jobs.index(exclude_job),
            viewers=self.viewers(),
            replay_options=self.options,
            batches=self.records.batches(),
            redo_requests=self.records.redo_requests(),
            now_ms=fmt.ms_now(),
        )

    async def collect(self, *, refresh: bool = False, exclude_job: str | None = None) -> Collected:
        # An explicit refresh waits for the robot; every other read uses the cached listing (see RemoteRecordings).
        listing = await (self.remote.get(force=True) if refresh else self.remote.current())
        local = await asyncio.to_thread(scan_local, self.root, active_transfers=self.jobs.active_transfers())
        collected = self.assemble(listing, local, exclude_job=exclude_job)
        if exclude_job is None:
            self._last = collected
        return collected

    def assemble(self, listing: RemoteListing, local: LocalSnapshot, *, exclude_job: str | None = None) -> Collected:
        ctx = self.context(listing, exclude_job=exclude_job)
        sheets = self.records.sheets()
        qc = self.records.qc_records()
        archives = self.records.archive_marks()
        events = self.records.segment_events()
        registered = self.records.derived()

        derived: dict[str, list[DerivedInfo]] = {}
        for did in sorted(set(registered) | set(local.derived_by_id)):
            reg, disk = registered.get(did), local.derived_by_id.get(did)
            source = (reg or {}).get("source_session_id") or (disk.source_session_id if disk else None)
            if not source:
                continue
            path = disk.path if disk else self.root / "processed" / did
            derived.setdefault(source, []).append(views.derived_info(
                did, path, disk.report if disk else None, disk.bytes if disk else None, reg, disk is not None,
            ))

        ids = set(listing.rows) | set(local.recordings) | set(sheets) | set(qc) | set(archives)
        if ctx.live_session and ctx.live_state in ("recording", "saving"):
            ids.add(ctx.live_session)
        ids = {i for i in ids if valid_session_name(i)}

        out: dict[str, Facts] = {}
        for sid in ids:
            rec = local.recordings.get(sid)
            replay_valid = False
            if rec is not None and rec.raw is not None and rec.replay is not None:
                known = self.verifier.cached(self.root, sid, self.options)
                replay_valid = known.valid if known is not None else rec.replay.candidate(self.options)
            src = Sources(
                session_id=sid, remote=listing.rows.get(sid), local=rec, sheet=sheets.get(sid),
                qc=tuple(qc.get(sid, ())), archive=archives.get(sid), events=tuple(events.get(sid, ())),
                derived=tuple(derived.get(sid, ())), replay_valid=replay_valid,
            )
            x = facts(src, ctx)
            # Records for sessions whose copies are gone and that never had business data are noise.
            if not (x.has_copy or x.sheet or x.qc_latest or x.archived or x.replay or x.incoming or x.in_progress):
                continue
            out[sid] = x
        order = sorted(out, key=lambda s: (views.started_ms(out[s]), s), reverse=True)
        return Collected(ctx=ctx, listing=listing, local=local, facts=out, order=order)

    async def facts_for(self, session_id: str, *, exclude_job: str | None = None, refresh: bool = False) -> tuple[Collected, Facts]:
        if not valid_session_name(session_id):
            raise not_found(session_id)
        c = await self.collect(exclude_job=exclude_job, refresh=refresh)
        x = c.facts.get(session_id)
        if x is None:
            raise not_found(session_id)
        return c, x

    # -- views ---------------------------------------------------------------------------

    async def list_view(self, params: dict[str, Any], *, refresh: bool = False) -> RecordingListView:
        c = await self.collect(refresh=refresh)
        rows = c.rows()
        counts = TodoCountsView()
        tabs = TabCountsView()
        visible: list[RecordingSummaryView] = []
        scoped_params = {**params, "tab": "all", "subfilter": None}
        for x, r in rows:
            todo = views.todo_flags(x)
            for key, hit in todo.items():
                if hit:
                    setattr(counts, key, getattr(counts, key) + 1)
            if views.matches(x, r, scoped_params):
                tabs.all += 1
                tabs.pending += views.matches(x, r, {"tab": "pending"})
                tabs.abnormal += views.matches(x, r, {"tab": "abnormal"})
            if views.matches(x, r, params):
                visible.append(r)
        counts.total = counts.transfer + counts.qc + counts.deferred + counts.cleanup
        batches = [
            BatchOptionView(id=b["id"], name=b["name"], task=b["task"], trial=b["trial"], redo=self.records.redo_count(b["id"]))
            for b in sorted(c.ctx.batches.values(), key=lambda b: b["started_at"] or "", reverse=True) if not b["imported"]
        ]
        live = self.live()
        return RecordingListView(
            rows=visible, counts=counts, tab_counts=tabs, storage=self._storage(c.listing.online),
            batches=batches, robot_online=c.listing.online, robot_error=c.listing.error,
            recording_gate=RecordingGateView(active=c.ctx.gate, state=live.state),
            mock_mode=self.config.mock_mode, notices=self.jobs.notices(),
            last_operator=str(self.store.get_setting(LAST_OPERATOR_KEY, "") or ""), library_rev=self.rev,
        )

    async def detail_view(self, session_id: str) -> RecordingDetailView:
        c, x = await self.facts_for(session_id)
        cache = x.src.local.replay if x.src.local else None
        return views.detail(x, c.ctx, cache.report if cache else None)

    def todo_total(self) -> int | None:
        c = self._last
        if c is None:
            return None
        return sum(sum(views.todo_flags(x).values()) for x in c.facts.values())

    def summary(self) -> DataSummaryView:
        c = self._last
        counts = TodoCountsView()
        if c is not None:
            for x in c.facts.values():
                for key, hit in views.todo_flags(x).items():
                    if hit:
                        setattr(counts, key, getattr(counts, key) + 1)
            counts.total = counts.transfer + counts.qc + counts.deferred + counts.cleanup
        return DataSummaryView(
            counts=counts,
            robot_online=c.listing.online if c else False,
            recording_gate_active=c.ctx.gate if c else False,
            active_jobs=self.jobs.active_count(),
            library_rev=self.rev,
        )

    def _storage(self, robot_online: bool) -> StorageView:
        per_seg = self.config.per_seg_gb
        try:
            probe = self.root if self.root.exists() else self.config.repo_root
            usage = shutil.disk_usage(probe)
            free_gb, total_gb = usage.free / 1024**3, usage.total / 1024**3
        except OSError:
            free_gb, total_gb = None, None

        def side(free: float | None, total: float | None, online: bool) -> StorageSideView:
            if free is None:
                return StorageSideView(online=online, free_text="—")
            ratio = free / total if total else None
            segs = int(free // per_seg) if per_seg > 0 else None
            low = online and ((ratio is not None and ratio < LOW_RATIO) or (segs is not None and segs < 3))
            return StorageSideView(
                online=online, free_gb=round(free, 1), free_text=f"{round(free)} GB",
                pct=round(ratio * 100) if ratio is not None else None, segments=segs, low=low,
            )

        return StorageView(local=side(free_gb, total_gb, True), robot=side(self.board_free_gb(), None, robot_online))

    # -- writes ----------------------------------------------------------------------------

    async def supplement(self, session_id: str, *, outcome: str, wearer: str, note: str) -> DataCommandResult:
        _c, x = await self.facts_for(session_id)
        if x.sheet and x.sheet.get("status") == "pending_accept":
            raise DataError(409, "PENDING_ACCEPT", session_id, "该段正在采集页验收", "请在采集页完成")
        if x.in_progress:
            raise DataError(409, "IN_PROGRESS", session_id, "录制尚未结束", "录制结束后再补记")
        if x.unreadable:
            raise DataError(409, "UNREADABLE", session_id, "元数据损坏, 无法补记", "请查看详情中的取证指引")
        if x.sheet is None and not x.has_copy:
            raise DataError(409, "NO_DATA", session_id, "无原始数据, 无法补记", "—")
        errors = validate_sheet(outcome, wearer)
        if errors:
            raise invalid("记录单", errors)
        try:
            revision = self.records.supplement(
                session_id, outcome=outcome, wearer=wearer.strip(), note=(note or "").strip(),
                anchor=None if x.sheet else views.anchor_from(x),
            )
        except WriteFailed as exc:
            raise write_failed("记录单", str(exc)) from exc
        self.bump()
        return DataCommandResult(revision=revision)

    async def archive(self, session_id: str, *, confirmed: bool, operator: str, location: str) -> DataCommandResult:
        _c, x = await self.facts_for(session_id)
        errors = validate_archive(confirmed, operator)
        if errors:
            raise invalid("归档", errors)
        if x.qc_latest is None and not x.legacy:
            raise DataError(409, "QC_REQUIRED", session_id, "尚未完成回放质检", "请先完成回放质检")
        try:
            self.records.set_archive(session_id, operator=operator.strip(), location=(location or "").strip())
        except WriteFailed as exc:
            raise write_failed("归档", str(exc)) from exc
        self.store.set_setting(LAST_OPERATOR_KEY, operator.strip())
        self.bump()
        return DataCommandResult()
