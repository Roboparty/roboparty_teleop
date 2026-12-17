"""B7 rules (backend/docs/data.md §4): four-source merge, stage, todo predicates, labels and action guards.

`facts()` normalises one recording from robot listing + local files + business records + live
jobs; every other function here reads only those facts, so list rows, detail, cleanup plans and
command admission all share one set of rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..contracts.data import DataActionView, LocationView, PillView, ProgressCellView, RowJobView
from .adapter import LocalRecording

GATE_TRANSFER = "录制期间不回传, 避免占用链路和磁盘"
GATE_CLEANUP = "录制期间暂不可清理, 避免占用链路和磁盘"
OFFLINE = "未连接到机器人"
ONLY_SAVED = "仅已保存的录制可回传, 请先查看原因与取证指引"
UNFINALIZED_NO_DELETE = "录制未正常收尾, 系统不删除未收尾数据, 请按取证指引人工处理"
VIEWER_LOCK = "该段正在回放质检中, 请先关闭质检工作区"
FIELD_REDO = "采集现场已标记需重采, 已计入批次待重采"
NO_BATCH = "该录制无采集批次, 无法安排重采"


def legacy_reason(version: Any) -> str:
    return f"旧版录制格式 (schema v{version}), 不支持离线回放质检与平滑"


QC_CONCLUSIONS: tuple[tuple[str, str, str], ...] = (
    ("passed", "合格", "ok"),
    ("conditional", "有条件可用", "warn"),
    ("rejected", "不合格", "err"),
)
_QC = {c[0]: c for c in QC_CONCLUSIONS}


def qc_text(conclusion: str | None) -> str:
    return _QC[conclusion][1] if conclusion in _QC else "待质检"


def qc_tone(conclusion: str | None) -> str:
    return _QC[conclusion][2] if conclusion in _QC else "neutral"


ACTIVE_JOB_STATES = frozenset({"queued", "waiting", "running"})


@dataclass(frozen=True)
class JobRef:
    """The active job item touching a recording (derived targets map to their source)."""

    job_id: str
    kind: str
    state: str
    stage_text: str
    progress: float | None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Context:
    robot_online: bool
    robot_host: str
    remote_root: str
    local_root: Path
    live_state: str
    live_session: str
    probe_ok: bool
    gate: bool
    jobs: dict[str, JobRef]
    viewers: frozenset[str]
    replay_options: dict[str, Any]
    batches: dict[str, dict[str, Any]]
    redo_requests: dict[str, dict[str, Any]]
    now_ms: int


@dataclass(frozen=True)
class DerivedInfo:
    derived_id: str
    bytes: int | None
    created_at: int | None
    sigma_ms: float | None
    gap_ms: float | None
    joints: list[dict[str, Any]]
    path: Path
    registered: bool
    on_disk: bool


@dataclass(frozen=True)
class Sources:
    session_id: str
    remote: dict[str, Any] | None = None
    local: LocalRecording | None = None
    sheet: dict[str, Any] | None = None
    qc: tuple[dict[str, Any], ...] = ()
    archive: dict[str, Any] | None = None
    events: tuple[dict[str, Any], ...] = ()
    derived: tuple[DerivedInfo, ...] = ()
    replay_valid: bool = False


def session_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """The session.json subset the robot listing carries (data.md §3.1 extra fields)."""
    if row.get("status") == "unreadable":
        return None
    return {
        "schema_version": row.get("schema_version"),
        "session_id": row.get("name"),
        "status": row.get("status"),
        "error": row.get("recorder_error"),
        "start_time_ns": row.get("start_time_ns") or 0,
        "closed_time_ns": row.get("closed_time_ns"),
        "task": row.get("task"),
        "ego_enabled": row.get("ego_enabled"),
        "missing_topics": row.get("missing_topics") or [],
        "queue_dropped": row.get("queue_dropped") or 0,
        "_from_listing": True,
    }


@dataclass(frozen=True)
class Facts:
    src: Sources
    session: dict[str, Any] | None
    eff: str
    status_unknown: bool
    unreadable: bool
    local_state: str
    local_verified: bool
    legacy: bool
    cache_only: bool
    partial: bool
    active: JobRef | None
    transfer_job: JobRef | None
    qc_latest: dict[str, Any] | None
    sheet: dict[str, Any] | None
    batch: dict[str, Any] | None
    acc: dict[str, Any] | None
    in_progress: bool
    has_copy: bool
    archived: bool
    redo_request: dict[str, Any] | None
    replay_valid: bool
    viewer_locked: bool
    robot_state: str
    gate: bool
    robot_online: bool

    @property
    def id(self) -> str:
        return self.src.session_id

    @property
    def robot(self) -> bool:
        return self.src.remote is not None

    @property
    def raw(self) -> bool:
        return self.src.local is not None and self.src.local.raw is not None

    @property
    def incoming(self) -> bool:
        return self.src.local is not None and self.src.local.incoming_bytes is not None

    @property
    def replay(self) -> bool:
        return self.src.local is not None and self.src.local.replay is not None

    @property
    def transfer(self) -> dict[str, Any] | None:
        return self.src.local.transfer if self.src.local else None


def facts(src: Sources, ctx: Context) -> Facts:
    remote, local = src.remote, src.local
    raw = local.raw if local else None
    live = ctx.live_state if ctx.live_session == src.session_id and ctx.live_state in ("recording", "saving", "unknown") else None
    metadata = remote if remote is not None else (raw.session if raw else None)

    eff, status_unknown = "none", False
    if (remote is not None and remote.get("status") == "unreadable") or (raw and raw.unreadable):
        eff = "unreadable"
    elif live:
        # A live probe takes precedence over either copy's metadata.
        status_unknown = not ctx.robot_online or not ctx.probe_ok or live == "unknown"
        eff = "recording" if status_unknown else live
    elif metadata is not None:
        if metadata.get("status") == "recording" and not metadata.get("closed_time_ns"):
            if ctx.robot_online and ctx.probe_ok and ctx.live_state != "unknown":
                eff = "unfinalized"
            else:
                eff, status_unknown = "recording", True
        else:
            eff = str(metadata.get("status") or "unknown")

    unreadable = eff == "unreadable" or bool(raw and raw.unreadable)
    session = raw.session if raw and not raw.unreadable else (session_from_row(remote) if remote else None)
    local_state = "present" if raw else "partial" if local and local.incoming_bytes is not None else "none"
    transfer = local.transfer if local else None
    local_verified = bool(
        raw and transfer and transfer.get("status") == "complete"
        and transfer.get("host") == ctx.robot_host and transfer.get("remote_root") == ctx.remote_root
    )
    legacy = session is not None and session.get("schema_version") not in (6, None)
    cache_only = raw is None and local is not None and local.replay is not None
    active = ctx.jobs.get(src.session_id)
    transfer_job = active if active and active.kind == "transfer" else None
    partial = local_state == "partial" and transfer_job is None
    qc_latest = src.qc[-1] if src.qc else None
    sheet = src.sheet
    batch = ctx.batches.get(sheet["batch_id"]) if sheet else None
    accs = sheet.get("acceptances") if sheet else None
    acc = accs[-1] if accs else None
    in_progress = eff in ("recording", "saving") or status_unknown
    has_copy = remote is not None or raw is not None
    return Facts(
        src=src, session=session, eff=eff, status_unknown=status_unknown, unreadable=unreadable,
        local_state=local_state, local_verified=local_verified, legacy=legacy, cache_only=cache_only,
        partial=partial, active=active, transfer_job=transfer_job, qc_latest=qc_latest, sheet=sheet,
        batch=batch, acc=acc, in_progress=in_progress, has_copy=has_copy, archived=src.archive is not None,
        redo_request=ctx.redo_requests.get(src.session_id), replay_valid=src.replay_valid,
        viewer_locked=src.session_id in ctx.viewers,
        robot_state="none" if remote is None else (eff if ctx.robot_online else "offline"),
        gate=ctx.gate, robot_online=ctx.robot_online,
    )


# -- todo predicates (data.md §4.3) ------------------------------------------------------


def is_pending_transfer(x: Facts) -> bool:
    return x.eff == "saved" and x.local_state != "present"


def is_pending_qc(x: Facts) -> bool:
    return x.local_state == "present" and x.qc_latest is None and not x.legacy and not x.unreadable


def is_pending_deferred(x: Facts) -> bool:
    if x.sheet is not None:
        return x.sheet.get("status") == "deferred"
    return not x.in_progress and not x.unreadable and not x.cache_only and x.has_copy


def is_pending_cleanup(x: Facts) -> bool:
    q = x.qc_latest
    return x.has_copy and (x.archived or bool(q and q["conclusion"] == "rejected" and q.get("reason", "").strip()))


def is_abnormal(x: Facts) -> bool:
    return (
        x.eff in ("incomplete", "unfinalized") or x.unreadable or x.legacy or x.partial or x.cache_only
        or x.status_unknown
    )


def stage_of(x: Facts) -> str:
    if x.in_progress:
        return "in_progress"
    if x.unreadable:
        return "corrupted"
    if x.eff in ("incomplete", "unfinalized") or x.legacy or x.cache_only or x.partial:
        return "abnormal"
    if x.transfer_job:
        return "transferring"
    if x.eff == "saved" and x.local_state != "present":
        return "pending_transfer"
    if x.local_state == "present" and x.qc_latest is None:
        return "pending_qc"
    if x.qc_latest is not None and not x.archived:
        return "pending_archive"
    if x.archived:
        return "archived"
    return "gone"


def capture_outcome(x: Facts) -> str:
    if x.sheet is None:
        return "无记录单"
    if x.sheet.get("status") == "pending_accept":
        return "待验收"
    if x.sheet.get("status") == "deferred" or not (x.acc and x.acc.get("outcome")):
        return "待补记"
    return str(x.acc["outcome"])


# -- admission reasons ---------------------------------------------------------------------


def lock_reason(x: Facts) -> str | None:
    if x.active is None:
        return None
    return "该段正在回传, 请稍后再试" if x.active.kind == "transfer" else "该段正在执行任务, 请稍后再试"


def transfer_block(x: Facts) -> str | None:
    """Why this recording cannot be (re)transferred now; None when allowed."""
    if x.eff in ("incomplete", "unfinalized"):
        return ONLY_SAVED
    if x.in_progress:
        return "录制尚未结束"
    if not x.robot:
        return "板端已无该录制"
    if x.eff != "saved":
        return "板端录制不可读"
    if x.local_state == "present":
        return "本机已有副本, 无需回传"
    if x.gate:
        return GATE_TRANSFER
    if not x.robot_online:
        return OFFLINE
    return lock_reason(x)


# -- labels (frontend design §3.3) -----------------------------------------------------------


def _abnormal_kind(x: Facts) -> str:
    if x.eff == "unfinalized":
        return "unfinalized"
    if x.eff == "incomplete":
        return "incomplete"
    if x.legacy:
        return "legacy"
    if x.cache_only:
        return "cache_only"
    return "partial"


def stage_pill(x: Facts, stage: str) -> PillView:
    if stage == "in_progress":
        if x.status_unknown:
            return PillView(text="状态未知", tone="warn")
        return PillView(text="保存中" if x.eff == "saving" else "录制中", tone="primary")
    if stage == "corrupted":
        return PillView(text="元数据损坏", tone="err")
    if stage == "abnormal":
        return {
            "unfinalized": PillView(text="未正常收尾", tone="err"),
            "incomplete": PillView(text="保存不完整", tone="err"),
            "legacy": PillView(text="旧格式", tone="warn"),
            "cache_only": PillView(text="孤立缓存", tone="warn"),
            "partial": PillView(text="回传中断" if x.eff == "saved" else "未完成下载", tone="warn"),
        }[_abnormal_kind(x)]
    if stage == "transferring":
        return PillView(text="回传中", tone="primary")
    if stage == "pending_transfer":
        return PillView(text="待回传", tone="neutral")
    if stage == "pending_qc":
        return PillView(text="待质检", tone="neutral")
    if stage == "pending_archive":
        c = x.qc_latest["conclusion"] if x.qc_latest else None
        if c == "rejected":
            return PillView(text="待重采", tone="err")
        if c == "conditional":
            return PillView(text="待归档 · 有告警", tone="warn")
        return PillView(text="待归档", tone="ok")
    if stage == "archived":
        return PillView(text="已归档 · 可清理" if x.has_copy else "已归档", tone="ok")
    return PillView(text="副本已清理", tone="neutral")


def progress_cells(x: Facts) -> list[ProgressCellView]:
    """Four cells [保存, 回传, 质检, 归档]. Tone is sent only as "warn" for "done but needs attention"
    (local copy unverified, conditional QC, interrupted transfer); otherwise the state sets the colour."""
    def cell(state: str, label: str, **extra: Any) -> ProgressCellView:
        return ProgressCellView(state=state, label=label, **extra)  # type: ignore[arg-type]

    job = x.transfer_job
    if x.in_progress:
        saved = cell("active", "保存中" if x.eff == "saving" else "录制中")
    elif x.unreadable:
        saved = cell("error", "元数据损坏")
    elif x.eff == "incomplete":
        saved = cell("error", "不完整")
    elif x.eff == "unfinalized":
        saved = cell("error", "未收尾")
    elif x.cache_only:
        saved = cell("pending", "无原始数据")
    else:
        saved = cell("done", "旧格式" if x.legacy else "已保存")

    if x.local_state == "present":
        transferred = cell("done", "下载时已校验" if x.local_verified else "本机存在 · 未校验",
                           **({} if x.local_verified else {"tone": "warn"}))
    elif job:
        transferred = cell("active", job.stage_text, progress=job.progress)
    elif x.partial:
        transferred = cell("error", "回传中断" if x.eff == "saved" else "未完成下载", tone="warn")
    elif x.cache_only:
        transferred = cell("error", "孤立缓存", tone="warn")
    elif not x.has_copy and (x.archived or x.qc_latest):
        transferred = cell("done", "已回传")
    else:
        transferred = cell("pending", "未回传")

    c = x.qc_latest["conclusion"] if x.qc_latest else None
    if c:
        qc = cell("error" if c == "rejected" else "done", qc_text(c), **({"tone": "warn"} if c == "conditional" else {}))
    else:
        qc = cell("pending", "不适用" if x.legacy else "未质检")
    arch = cell("done", "已归档") if x.archived else cell("pending", "未归档")
    return [saved, transferred, qc, arch]


_EFF_TEXT = {
    "saved": "已保存 (saved)", "incomplete": "保存不完整 (incomplete)", "unfinalized": "未正常收尾",
    "recording": "录制中", "saving": "保存中", "unreadable": "元数据损坏",
}


def location(x: Facts) -> LocationView:
    events = x.src.events
    if x.robot:
        robot_sub = "板端保留" if x.robot_online else "板端未连接"
    elif x.transfer or any(e["kind"] == "cleanup" and e["detail"].get("scope") == "robot" for e in events) or any(
        e["kind"] == "transfer_completed" for e in events
    ):
        robot_sub = "板端已清理"
    else:
        robot_sub = ""
    eff_text = _EFF_TEXT.get(x.eff, x.eff)
    if x.transfer_job:
        return LocationView(main="板端 → 本机", sub=x.transfer_job.stage_text, tone="primary")
    if x.local_state == "present":
        if x.unreadable:
            return LocationView(main="本机 · 元数据损坏", sub=robot_sub, tone="err")
        if x.local_verified:
            return LocationView(main="本机 · 下载时已校验", sub=robot_sub, tone="ok")
        return LocationView(main="本机存在 · 未经系统回传校验", sub=robot_sub, tone="warn")
    if x.local_state == "partial":
        main = "本机暂存 (可续传)" if x.eff == "saved" else "本机暂存 (未完成下载)"
        return LocationView(main=main, sub=robot_sub, tone="warn")
    if x.robot:
        if not x.robot_online:
            return LocationView(main="仅板端", sub=f"板端未连接 · 上次: {eff_text}", tone="neutral")
        tone = "err" if x.eff in ("incomplete", "unfinalized", "unreadable") else "neutral"
        return LocationView(main="仅板端", sub=eff_text, tone=tone)  # type: ignore[arg-type]
    if x.cache_only:
        return LocationView(main="仅缓存 (孤立)", sub="无原始数据", tone="warn")
    return LocationView(main="副本已清理", sub="仅保留记录" if x.archived else "", tone="neutral")


# -- actions (data.md §4.2) ----------------------------------------------------------------


def act(id: str, label: str, **extra: Any) -> DataActionView:
    return DataActionView(id=id, label=label, **extra)


def off(a: DataActionView, reason: str | None, diag: str | None = None) -> DataActionView:
    return a.model_copy(update={"enabled": False, "disabled_reason": reason, "diagnostic_target": diag})


def _placeholder(label: str, reason: str) -> DataActionView:
    return DataActionView(id="none", label=label, enabled=False, disabled_reason=reason, placeholder=True)


def guard_transfer(a: DataActionView, x: Facts) -> DataActionView:
    reason = transfer_block(x)
    return off(a, reason, "robot_ssh" if reason == OFFLINE else None) if reason else a


def guard_cleanup(a: DataActionView, x: Facts) -> DataActionView:
    """The cleanup entry only blocks what no scope could do; per-scope refusals come from the plan."""
    if x.eff == "unfinalized":
        return off(a, UNFINALIZED_NO_DELETE)
    if x.in_progress or x.unreadable:
        return off(a, "录制未明确结束或元数据损坏, 不可清理")
    if x.gate:
        return off(a, GATE_CLEANUP)
    lock = lock_reason(x)
    if lock:
        return off(a, lock)
    if not x.robot_online and x.robot and not x.raw and not x.incoming and not x.replay and not x.src.derived:
        return off(a, OFFLINE, "robot_ssh")
    return a


def guard_local(a: DataActionView, x: Facts) -> DataActionView:
    if not x.raw:
        return off(a, "本机无原始数据, 请先回传")
    if x.legacy:
        return off(a, legacy_reason((x.session or {}).get("schema_version")))
    if x.active and x.active.kind != "replay_build":
        return off(a, lock_reason(x))
    return a


def redo_action(x: Facts) -> DataActionView:
    a = act("redo", "已安排重采" if x.redo_request else "安排重采", primary=True)
    if x.sheet and x.sheet.get("status") == "redo":
        return off(a, FIELD_REDO)
    if x.batch is None or x.batch.get("imported"):
        return off(a, NO_BATCH)
    if x.redo_request:
        return off(a, f"已安排重采, 批次「{x.batch['name']}」待重采已 +1")
    return a


def _primary(a: DataActionView) -> DataActionView:
    return a.model_copy(update={"primary": True})


def actions_for(x: Facts, stage: str) -> tuple[DataActionView | None, list[DataActionView]]:
    """Primary button and the "more" menu. A None primary means the inline job progress takes its place."""
    detail = act("detail", "查看详情")
    supplement = act("supplement", "补填记录单") if is_pending_deferred(x) else None
    cleanup = guard_cleanup(act("cleanup", "清理…"), x)
    qc = guard_local(act("qc", "回放质检"), x)
    smooth = guard_local(act("smooth", "生成平滑版本"), x)
    cleanup_cache = None
    if x.replay:
        base = act("cleanup_cache", "清理回放缓存")
        cleanup_cache = off(base, VIEWER_LOCK) if x.viewer_locked else guard_cleanup(base, x)
    active_job = x.active if x.active and x.active.kind != "smooth" else None

    def keep(*items: DataActionView | None) -> list[DataActionView]:
        return [i for i in items if i is not None]

    if x.in_progress:
        reason = "录制状态未知 (板端探针离线), 暂不可回传与清理" if x.status_unknown else "录制尚未结束, 暂不可回传与清理"
        label = "状态未知" if x.status_unknown else "保存中" if x.eff == "saving" else "录制中"
        return _placeholder(label, reason), keep(detail)
    if x.unreadable:
        return _placeholder("元数据损坏", "session.json 无法解析, 禁止回传与清理, 请查看详情"), keep(detail)
    if active_job:
        kind = active_job.kind
        cancel = (
            act("cancel_transfer", "取消回传") if kind == "transfer"
            else act("cancel_job", "取消生成回放") if kind == "replay_build" else None
        )
        return None, keep(cancel, detail)
    if x.eff == "unfinalized":
        return act("forensic", "查看原因与取证指引", primary=True), keep(detail, supplement, cleanup)
    if x.eff == "incomplete":
        return act("forensic", "查看原因与取证指引", primary=True), keep(
            guard_transfer(act("transfer", "回传"), x), detail, supplement, cleanup)
    if x.partial:
        if x.eff == "saved":
            return guard_transfer(act("resume_transfer", "继续", primary=True), x), keep(
                guard_cleanup(act("cleanup_incoming", "清理暂存"), x), detail, supplement)
        return act("cleanup", "清理…", primary=True), keep(guard_transfer(act("resume_transfer", "继续下载"), x), detail)
    if x.cache_only and cleanup_cache is not None:
        return cleanup_cache.model_copy(update={"label": "清理…", "primary": True}), keep(detail)
    if x.legacy:
        if x.eff == "saved" and x.local_state != "present":
            return guard_transfer(act("transfer", "回传", primary=True), x), keep(
                detail, supplement, act("archive", "标记已归档") if not x.archived else None, qc, smooth, cleanup)
        archive = None if x.archived else act("archive", "标记已归档", primary=True)
        primary = archive or (_primary(cleanup) if x.has_copy else None)
        return primary, keep(detail, supplement, qc, smooth, cleanup if archive and x.has_copy else None)
    if stage == "pending_transfer":
        return guard_transfer(act("transfer", "回传", primary=True), x), keep(detail, supplement, cleanup)
    if stage == "pending_qc":
        return _primary(qc), keep(supplement or act("supplement", "修订记录单"), cleanup_cache, smooth, cleanup, detail)
    if stage == "pending_archive":
        c = x.qc_latest["conclusion"] if x.qc_latest else None
        if c == "passed":
            return act("archive", "标记已归档", primary=True), keep(qc, smooth, supplement, cleanup, detail)
        if c == "conditional":
            return act("view_warnings", "查看告警", primary=True), keep(
                act("archive", "标记已归档"), qc, smooth, supplement, cleanup, detail)
        return redo_action(x), keep(cleanup, qc, supplement, detail)
    if stage == "archived":
        return (_primary(cleanup) if x.has_copy else None), keep(
            detail, supplement, qc if x.raw else None, smooth if x.raw else None)
    return None, keep(detail, supplement)


def derived_actions(x: Facts) -> list[DataActionView]:
    clean = act("cleanup_processed", "清理派生")
    return [act("derived_detail", "查看指标"), off(clean, GATE_CLEANUP) if x.gate else clean]


def select_block(x: Facts) -> str | None:
    if x.in_progress:
        return "录制尚未结束, 不可选入批量操作"
    if x.unreadable:
        return "元数据损坏, 不可回传与清理"
    return lock_reason(x) if x.active and x.active.kind != "smooth" else None


def row_job(x: Facts) -> RowJobView | None:
    if x.active is None or x.active.kind == "smooth":
        return None
    a = x.active
    return RowJobView(
        job_id=a.job_id, kind=a.kind, state=a.state, stage_text=a.stage_text,  # type: ignore[arg-type]
        progress=a.progress, cancellable=a.kind != "cleanup",
    )
