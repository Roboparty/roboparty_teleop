"""B8 QC service (backend/docs/data.md §6.1–6.2): L1–L4 checklist, suggested conclusion, strict save, redo.

L2 shows numbers only, never pass/fail thresholds. Report warnings carry no time, so only L4 field
marks can be located on the timeline. Warning acks bind to the current `.rrd` SHA256, so rebuilding
the cache invalidates them; saved QC history is never rewritten.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from ..contracts.data import (
    ConclusionOptionView,
    DataCommandResult,
    L1ItemView,
    L1View,
    L2RowView,
    L2View,
    L3ItemView,
    L4View,
    QcHistoryView,
    QcWorkspaceView,
    ReplayView,
    VideoRowView,
    ViewerPreviewView,
)
from ..library import fmt, views
from ..library.errors import DataError, invalid, write_failed
from ..library.rules import FIELD_REDO, NO_BATCH, QC_CONCLUSIONS, Facts, capture_outcome, legacy_reason, qc_text, qc_tone, redo_action
from ..library.service import LAST_OPERATOR_KEY
from ..library.tools import replay_env_ready
from ..library.validate import parse_ranges, validate_qc
from ..store.records import WriteFailed
from .viewer import ViewerStartupError

if TYPE_CHECKING:
    from ..jobs.engine import JobEngine
    from ..jobs.runners import ReplayBuildRunner
    from ..library.service import DataLibrary
    from .viewer import ViewerManager

L3_ITEMS = (
    ("continuous", "身体与双手曲线连续"),
    ("follow", "reference 与 actual 基本跟随, 无明显发散"),
    ("endpoints", "段头已处于跟随状态, 段尾回到站姿"),
)
L3_VIDEO = ("video", "双目视频连续清晰")


@dataclass
class Draft:
    acked: dict[str, str] = field(default_factory=dict)  # warning key → rrd_sha256 it was acked against
    l3: dict[str, bool] = field(default_factory=dict)


@dataclass
class QcState:
    """What the workspace needs about the replay cache, from a full (hashing) validation."""

    valid: bool
    reason: str
    report: dict[str, Any] | None
    rrd_sha: str | None


class QcService:
    def __init__(self, library: DataLibrary, jobs: JobEngine, viewers: ViewerManager, replay: ReplayBuildRunner, *, mock: bool) -> None:
        self.library = library
        self.jobs = jobs
        self.viewers = viewers
        self.replay = replay
        self.mock = mock
        self.drafts: dict[str, Draft] = {}

    def on_rebuilt(self, session_id: str) -> None:
        self.drafts.pop(session_id, None)

    async def _cache(self, x: Facts) -> QcState:
        if not x.raw or not x.replay:
            return QcState(False, "未生成", None, None)
        check = await asyncio.to_thread(self.library.verifier.verify, self.library.root, x.id, self.library.options)
        return QcState(check.valid, check.reason, check.report if check.valid else None, check.rrd_sha256)

    def _replay_view(self, x: Facts, cache: QcState, *, read_only: bool, origin: str) -> ReplayView:
        if not x.raw:
            return ReplayView(state="no_raw", message="本机无原始数据, 请先回传")
        if x.legacy:
            return ReplayView(state="legacy", message=legacy_reason((x.session or {}).get("schema_version")))
        if x.active and x.active.kind == "replay_build":
            return ReplayView(state="building", stage_text=x.active.stage_text, progress=x.active.progress, job_id=x.active.job_id)
        if not self.mock and not replay_env_ready(self.library.config.teleop_dir):
            return ReplayView(state="env_missing", message="本机缺少回放环境 (.venv-replay)")
        if cache.valid:
            viewer = self.viewers.get(x.id)
            if viewer is not None and viewer.exited:
                return ReplayView(state="exited", message="回放进程已退出")
            if viewer is not None:
                return self._ready(x.id, viewer.viewer_id, origin)
            return ReplayView(state="opening")
        if read_only:
            return ReplayView(state="permission_required", message="回放缓存需要生成或重建, 请先接管操作")
        failed = self.replay.last_error.get(x.id)
        if failed:
            return ReplayView(state="failed", message=failed)
        return ReplayView(state="opening")

    def _ready(self, session_id: str, viewer_id: str, origin: str) -> ReplayView:
        rrd = f"{origin}/replay/{viewer_id}/recording.rrd"
        return ReplayView(
            state="ready", viewer_id=viewer_id, rrd_url=rrd, mock=self.mock,
            iframe_url=None if self.mock else f"/replay/{viewer_id}/viewer/?url={quote(rrd, safe='')}",
        )

    # -- workspace --------------------------------------------------------------------------

    def _l1_items(self, x: Facts, cache: QcState, *, building: bool) -> list[L1ItemView]:
        s = x.session or {}
        counts = s.get("message_counts") or {}
        topics = list(s.get("topics") or [])
        missing = list(s.get("missing_topics") or [])
        all_counts = bool(topics) and all(int(counts.get(t) or 0) > 0 for t in topics)
        t = x.transfer
        return [
            L1ItemView(key="verified", label="下载校验通过", passed=x.local_verified,
                       detail=f"下载时已校验 · 来源 {t.get('host')}" if x.local_verified and t else "无匹配的完成传输记录 (本机存在 · 未经系统回传校验)"),
            L1ItemView(key="saved", label="板端结果为已保存 (saved)", passed=s.get("status") == "saved",
                       detail=f"session.json status = {s.get('status')}" if s else "—"),
            L1ItemView(key="topics", label=f"预期话题齐全且消息数 > 0 ({len(topics)} 路)", passed=bool(s) and not missing and all_counts,
                       detail=f"缺失 {', '.join(missing)}" if missing else "全部话题有消息" if all_counts else "存在消息数为 0 的话题"),
            L1ItemView(key="report", label="回放报告生成完整 (complete)",
                       passed=True if cache.valid else None if building else False,
                       detail="report.json status = complete, 源签名与 replay.rrd 校验通过" if cache.valid
                       else "生成中…" if building else cache.reason),
        ]

    async def workspace(self, session_id: str, *, read_only: bool, origin: str = "") -> QcWorkspaceView:
        c, x = await self.library.facts_for(session_id)
        cache = await self._cache(x)
        s = x.session or {}
        draft = self.drafts.get(session_id) or Draft()
        report = cache.report
        ego = bool(s.get("ego_enabled"))
        replay = self._replay_view(x, cache, read_only=read_only, origin=origin)

        topics = list(s.get("topics") or [])
        l1 = self._l1_items(x, cache, building=replay.state == "building")
        warnings = views.warnings_of(report, draft.acked, cache.rrd_sha)
        l1_pass = all(i.passed is True for i in l1)
        data_failed = any(i.passed is False for i in l1 if i.key != "report")
        suggested = (
            "rejected" if data_failed else None if not cache.valid
            else "rejected" if not l1_pass else "conditional" if warnings else "passed"
        )

        rows, videos = [], []
        if report:
            for topic, v in (report.get("topics") or {}).items():
                if topic not in topics and not (v or {}).get("count"):
                    continue
                nonfinite = sum(int(n) for n in ((v or {}).get("nonfinite_values") or {}).values())
                rows.append(L2RowView(
                    topic=topic, label=views.TOPIC_LABEL.get(topic, topic), ego=topic in views.EGO_TOPICS,
                    count=v.get("count"), hz=views._round(v.get("rate_hz"), 2), max_gap=views._round(v.get("max_interval_ms")),
                    stale=v.get("gaps_over_threshold"), seq=v.get("sequence_missing") if topic in views.EGO_TOPICS else None,
                    nonfinite=nonfinite,
                ))
            if ego:
                for topic, v in (report.get("videos") or {}).items():
                    info = (report.get("topics") or {}).get(topic) or {}
                    first, last = info.get("first_time_ns"), info.get("last_time_ns")
                    videos.append(VideoRowView(
                        topic=topic, label="左目" if "left" in topic else "右目", frames=int(v.get("frames") or 0),
                        duration_s=round((int(last) - int(first)) / 1e9, 1) if first and last else None,
                    ))
        l3_items = [*L3_ITEMS, *([L3_VIDEO] if ego else [])]
        outcome = capture_outcome(x)
        dur = views.duration_s(s) or 0.0
        return QcWorkspaceView(
            session_id=x.id, task=views.task_name(x),
            batch=None if not x.batch or x.batch.get("imported") else x.batch["name"],
            duration_s=dur, ego_applicable=ego, replay=replay,
            viewer=ViewerPreviewView(seed=x.id, duration=dur, ego=ego, marks=views.marks(x), video_frames=videos),
            l1=L1View(items=l1, passed=l1_pass, warnings=warnings),
            l2=L2View(rows=rows, videos=videos, has_ego=ego),
            l3=[L3ItemView(key=k, label=label, checked=bool(draft.l3.get(k))) for k, label in l3_items],
            l4=L4View(outcome=outcome, wearer=views.wearer(x), note=(x.acc or {}).get("note") or "",
                      field_redo=bool(x.sheet and x.sheet.get("status") == "redo"), marks=views.marks(x),
                      failed_hint="任务失败, 通常不合格" if outcome == "失败" else None),
            conclusions=[ConclusionOptionView(id=i, label=label, tone=tone) for i, label, tone in QC_CONCLUSIONS],  # type: ignore[arg-type]
            suggested=suggested, suggested_text=qc_text(suggested) if suggested else None,  # type: ignore[arg-type]
            history=[
                QcHistoryView(revision=r["revision"], conclusion=r["conclusion"], text=qc_text(r["conclusion"]),
                              tone=qc_tone(r["conclusion"]), reason=r.get("reason") or "", ranges=list(r.get("ranges") or []),  # type: ignore[arg-type]
                              operator=r["operator"], time=fmt.date_time(fmt.iso_to_ms(r["at"])))
                for r in reversed(x.src.qc)
            ],
            latest=x.qc_latest["conclusion"] if x.qc_latest else None,
            archived=x.archived, redo_action=redo_action(x),
            operator_default=str(self.library.store.get_setting(LAST_OPERATOR_KEY, "") or ""),
            seek_supported=False,
        )

    # -- replay open/close ----------------------------------------------------------------------

    async def open_replay(self, session_id: str, *, is_operator: bool, origin: str) -> ReplayView:
        _c, x = await self.library.facts_for(session_id)
        if not x.raw:
            return ReplayView(state="no_raw", message="本机无原始数据, 请先回传")
        if x.legacy:
            return ReplayView(state="legacy", message=legacy_reason((x.session or {}).get("schema_version")))
        if not self.mock and not replay_env_ready(self.library.config.teleop_dir):
            return ReplayView(state="env_missing", message="本机缺少回放环境 (.venv-replay)")
        cache = await self._cache(x)
        if cache.valid:
            try:
                viewer = await self.viewers.open(session_id, lambda vid: f"{origin}/replay/{vid}/recording.rrd")
            except (OSError, ViewerStartupError) as exc:
                return ReplayView(state="failed", message=str(exc))
            self.library.bump()
            return self._ready(session_id, viewer.viewer_id, origin)
        if x.active and x.active.kind == "replay_build":
            return ReplayView(state="building", stage_text=x.active.stage_text, progress=x.active.progress, job_id=x.active.job_id)
        if x.active:
            raise DataError(409, "LOCKED", session_id, "该段正在执行任务", "请稍后再试")
        if x.viewer_locked:
            raise DataError(409, "VIEWER_LOCK", session_id, "旧回放正在使用, 无法重建缓存", "先关闭回放后重新加载")
        if not is_operator:
            # Building writes to disk: read-only windows get a stable prompt, never an automatic retry loop.
            return ReplayView(state="permission_required", message="回放缓存需要生成或重建, 请先接管操作")
        self.replay.last_error.pop(session_id, None)
        job = self.jobs.create("replay_build", [session_id])
        return ReplayView(state="building", stage_text="排队中", progress=0.0, job_id=job.id)

    async def close_replay(self, session_id: str) -> None:
        await self.viewers.close(session_id)
        self.library.bump()

    # -- drafts & save --------------------------------------------------------------------------

    async def ack(self, session_id: str, key: str, acked: bool) -> DataCommandResult:
        _c, x = await self.library.facts_for(session_id)
        cache = await self._cache(x)
        if not cache.valid:
            raise DataError(409, "NO_REPORT", session_id, "回放报告未生成或已失效", "等待生成完成")
        keys = {w.key for w in views.warnings_of(cache.report)}
        if key not in keys:
            raise DataError(409, "STALE_WARNING", "告警", "告警已失效 (回放缓存已重建)", "刷新质检工作区")
        draft = self.drafts.setdefault(session_id, Draft())
        if acked:
            draft.acked[key] = cache.rrd_sha or ""
        else:
            draft.acked.pop(key, None)
        return DataCommandResult()

    async def l3(self, session_id: str, key: str | None, checked: bool, all_keys: list[str] | None) -> DataCommandResult:
        await self.library.facts_for(session_id)
        valid = {k for k, _ in (*L3_ITEMS, L3_VIDEO)}
        draft = self.drafts.setdefault(session_id, Draft())
        if all_keys:
            for k in all_keys:
                if k in valid:
                    draft.l3[k] = True
        elif key in valid:
            draft.l3[key] = bool(checked)
        else:
            raise DataError(400, "BAD_ITEM", "目检项", "未知的目检项", "刷新质检工作区")
        return DataCommandResult()

    async def save(self, session_id: str, *, conclusion: str | None, reason: str, ranges: str, operator: str) -> DataCommandResult:
        _c, x = await self.library.facts_for(session_id)
        if not x.raw:
            raise DataError(409, "NO_RAW", session_id, "本机无原始数据", "请先回传")
        if x.legacy:
            raise DataError(409, "LEGACY", session_id, legacy_reason((x.session or {}).get("schema_version")), "—")
        cache = await self._cache(x)
        draft = self.drafts.get(session_id) or Draft()
        warnings = views.warnings_of(cache.report, draft.acked, cache.rrd_sha)
        l1_passed = all(i.passed is True for i in self._l1_items(x, cache, building=False))
        errors = validate_qc(
            sum(1 for w in warnings if not w.acked), conclusion, reason, ranges, operator, l1_passed=l1_passed,
        )
        if errors:
            raise invalid("质检结论", errors)
        assert conclusion is not None
        try:
            revision = self.library.records.append_qc(
                session_id, conclusion=conclusion, reason=(reason or "").strip(),
                ranges=parse_ranges(ranges) if conclusion == "conditional" else [],
                l3=dict(draft.l3), acked=[w.key for w in warnings if w.acked], operator=operator.strip(),
            )
        except WriteFailed as exc:
            raise write_failed("质检结论", str(exc)) from exc
        self.library.store.set_setting(LAST_OPERATOR_KEY, operator.strip())
        self.library.bump()
        return DataCommandResult(revision=revision)

    # -- redo (data.md §6.2) ----------------------------------------------------------------------

    async def redo(self, session_id: str) -> DataCommandResult:
        records = self.library.records
        existing = records.redo_requests().get(session_id)
        batches = records.batches()
        if existing is not None:
            batch = batches.get(existing["batch_id"]) or {}
            return DataCommandResult(already=True, batch=batch.get("name"), batch_closed=batch.get("state") == "closed",
                                     redo=records.redo_count(existing["batch_id"]))
        _c, x = await self.library.facts_for(session_id)
        q = x.qc_latest
        if not q or q["conclusion"] != "rejected":
            raise DataError(409, "NOT_REJECTED", session_id, "仅质检不合格的录制可安排重采", "先完成质检")
        if x.sheet and x.sheet.get("status") == "redo":
            raise DataError(409, "FIELD_REDO", session_id, FIELD_REDO, "无需重复安排")
        if x.batch is None or x.batch.get("imported"):
            raise DataError(409, "NO_BATCH", session_id, NO_BATCH, "在采集页新建批次重新采集")
        try:
            created = records.request_redo(session_id, batch_id=x.batch["id"], qc_revision=q["revision"], reason=q.get("reason") or "")
        except WriteFailed as exc:
            raise write_failed("重采登记", str(exc)) from exc
        self.library.bump()
        return DataCommandResult(already=not created, batch=x.batch["name"], batch_closed=x.batch.get("state") == "closed",
                                 redo=records.redo_count(x.batch["id"]))

