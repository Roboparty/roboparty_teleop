"""B7 view assembly (backend/docs/data.md §4.1, §4.4): list rows and the detail drawer.

Each part of the detail reads only its authoritative source: capture ← business records + session.json,
transfer ← transfers/<id>.json, QC ← qc_records + report.json, post-processing ← processed/,
archive & cleanup ← archive_marks + segment_events.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
from typing import Any

from ..contracts.data import (
    DerivedDetailView,
    DerivedRowView,
    EgoInfoView,
    ForensicView,
    JointMetricView,
    MachineMetaView,
    MarkView,
    PathView,
    RecordingDetailView,
    RecordingSummaryView,
    ReplaySummaryView,
    SheetDefaultsView,
    SheetInfoView,
    SheetRevisionView,
    TimelineEntryView,
    TimelineStageView,
    TopicBriefView,
    TopicCountView,
    TransferFileView,
    TransferInfoView,
    WarningView,
)
from ..teleop.parser import DEVICE_LABELS
from . import fmt
from .rules import (
    Context,
    Facts,
    actions_for,
    capture_outcome,
    derived_actions,
    is_abnormal,
    is_pending_cleanup,
    is_pending_deferred,
    is_pending_qc,
    is_pending_transfer,
    location,
    progress_cells,
    qc_text,
    qc_tone,
    row_job,
    select_block,
    stage_of,
    stage_pill,
)

EGO_TOPICS = ("/ego/left/video", "/ego/right/video", "/ego/accel", "/ego/gyro")
TOPIC_LABEL = {
    "/joint_states": "关节状态", "/imu": "IMU", "/action": "动作", "/tracking/current_reference": "跟踪参考",
    "/dexhand_left/cmd": "左手命令", "/dexhand_right/cmd": "右手命令",
    "/ego/left/video": "左目视频", "/ego/right/video": "右目视频", "/ego/accel": "EGO 加速度", "/ego/gyro": "EGO 陀螺仪",
}
CLEANUP_SCOPE_TEXT = {"robot": "删除板端副本", "cache": "清理回放缓存", "local": "删除本机录制及缓存", "processed": "清理派生后处理"}


def ns_to_ms(ns: Any) -> int | None:
    try:
        return int(int(ns) / 1_000_000) if ns else None
    except (TypeError, ValueError):
        return None


def duration_s(session: dict[str, Any] | None) -> float | None:
    if not session:
        return None
    start, end = session.get("start_time_ns"), session.get("closed_time_ns")
    try:
        return (int(end) - int(start)) / 1e9 if start and end else None
    except (TypeError, ValueError):
        return None


def started_ms(x: Facts) -> int:
    s = x.session or {}
    return ns_to_ms(s.get("start_time_ns")) or fmt.session_id_ms(x.id) or 0


def total_bytes(x: Facts) -> int | None:
    local = x.src.local
    if local and local.raw:
        return local.raw.bytes
    if x.src.remote and x.src.remote.get("bytes") is not None:
        return int(x.src.remote["bytes"])
    if local and local.incoming_bytes is not None:
        return local.incoming_bytes
    if local and local.replay:
        return local.replay.rrd_bytes
    return None


def task_name(x: Facts) -> str | None:
    return (x.batch or {}).get("task") or (x.session or {}).get("task")


def wearer(x: Facts) -> str | None:
    return (x.acc or {}).get("wearer") or (x.batch or {}).get("wearer") or None


def marks(x: Facts) -> list[MarkView]:
    return [
        MarkView(tag=m["tag"], note=m.get("note") or "", elapsed_s=float(m["elapsed_s"]), at=fmt.elapsed(float(m["elapsed_s"])))
        for m in (x.sheet or {}).get("marks", [])
    ]


def device_label(x: Facts) -> str | None:
    raw = (x.batch or {}).get("device")
    return DEVICE_LABELS.get(raw, raw) if raw else None


def derived_label(sigma: Any) -> str:
    return f"派生 · 上半身平滑 {_num(sigma)}ms"


def _num(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def replay_state(x: Facts) -> str:
    if x.replay_valid:
        return "complete"
    if x.active and x.active.kind == "replay_build":
        return "building"
    return "stale" if x.replay else "none"


def search_text(x: Facts) -> str:
    parts = [x.id, task_name(x), (x.batch or {}).get("name"), wearer(x), (x.acc or {}).get("note")]
    return " ".join(p for p in parts if p).lower()


def todo_flags(x: Facts) -> dict[str, bool]:
    return {
        "transfer": is_pending_transfer(x),
        "qc": is_pending_qc(x),
        "deferred": is_pending_deferred(x),
        "cleanup": is_pending_cleanup(x),
    }


def summarize(x: Facts, ctx: Context) -> RecordingSummaryView:
    stage = stage_of(x)
    primary, secondary = actions_for(x, stage)
    s = x.session
    dur = duration_s(s)
    if dur is None and x.sheet and not x.unreadable and not x.in_progress:
        dur = x.sheet.get("duration_s") or None
    if dur is None and x.in_progress:
        dur = max(0.0, (ctx.now_ms - started_ms(x)) / 1000)
    blocked = select_block(x)
    c = x.qc_latest["conclusion"] if x.qc_latest else None
    derived_rows = [
        DerivedRowView(
            derived_id=d.derived_id, source_session_id=x.id, label=derived_label(d.sigma_ms), bytes=d.bytes,
            created_at=d.created_at, sigma_ms=d.sigma_ms, gap_ms=d.gap_ms, actions=derived_actions(x),
        )
        for d in x.src.derived if d.on_disk
    ]
    if x.active and x.active.kind == "smooth":
        sigma = x.active.options.get("sigma_ms")
        derived_rows.append(DerivedRowView(
            derived_id=f"{x.id}_upper_gaussian{_num(sigma)}ms", source_session_id=x.id, label=derived_label(sigma),
            pending=True, stage_text=x.active.stage_text, progress=x.active.progress, job_id=x.active.job_id,
        ))
    if c:
        qc_label = qc_text(c)
    elif x.legacy:
        qc_label = "不适用"
    elif x.local_state == "present" or x.eff == "saved":
        qc_label = "待质检"
    else:
        qc_label = "—"
    return RecordingSummaryView(
        session_id=x.id,
        started_at=started_ms(x),
        duration_s=dur,
        total_bytes=total_bytes(x),
        task_name=task_name(x),
        batch_id=(x.sheet or {}).get("batch_id"),
        batch_name=(x.batch or {}).get("name"),
        trial=bool((x.batch or {}).get("trial")),
        has_sheet=x.sheet is not None,
        wearer=wearer(x),
        device=device_label(x),
        ego_enabled=s.get("ego_enabled") if s else None,
        mark_count=len((x.sheet or {}).get("marks", [])),
        robot_state=x.robot_state,  # type: ignore[arg-type]
        last_known_robot_state=x.eff,
        schema_version=s.get("schema_version") if s else None,
        legacy_schema=x.legacy,
        segment_status=(x.sheet or {}).get("status") or "none",  # type: ignore[arg-type]
        local_state=x.local_state,  # type: ignore[arg-type]
        local_verified=x.local_verified,
        location=location(x),
        replay_state=replay_state(x),  # type: ignore[arg-type]
        capture_outcome=capture_outcome(x),
        qc_conclusion=c,  # type: ignore[arg-type]
        qc_text=qc_label,
        qc_tone=qc_tone(c),  # type: ignore[arg-type]
        archived=x.archived,
        stage=stage,  # type: ignore[arg-type]
        stage_pill=stage_pill(x, stage),
        progress_cells=progress_cells(x),
        flags=[f for f in ("field_redo" if (x.sheet or {}).get("status") == "redo" else None,
                           "status_unknown" if x.status_unknown else None) if f],
        next_action=primary,
        actions=secondary,
        active_job=row_job(x),
        derived=derived_rows,
        selectable_for_batch=blocked is None,
        select_disabled_reason=blocked,
    )


def matches(x: Facts, row: RecordingSummaryView, p: dict[str, Any]) -> bool:
    todo = todo_flags(x)
    pending = any(todo.values()) or row.stage == "transferring"
    tab, sub = p.get("tab") or "pending", p.get("subfilter")
    if tab == "pending" and not pending:
        return False
    if tab == "abnormal" and not is_abnormal(x):
        return False
    if tab == "pending" and sub and not todo.get(sub):
        return False
    loc = p.get("location") or "all"
    if loc == "local" and not (x.local_state != "none" or x.cache_only):
        return False
    if loc == "remote" and not (x.robot and x.local_state != "present"):
        return False
    batch = p.get("batch")
    if batch == "__none__" and row.has_sheet and row.batch_id != "imported":
        return False
    if batch and batch != "__none__" and batch not in (row.batch_id, row.batch_name):
        return False
    q = (p.get("q") or "").strip().lower()
    if q and q not in search_text(x):
        return False
    return True


# -- warnings ----------------------------------------------------------------------------


def warning_key(index: int, text: str) -> str:
    return f"{index + 1}-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}"


_WARN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^Missing recorded topic: (\S+)$"), "录制话题 {t} 没有任何消息"),
    (re.compile(r"^Timing/sequence gaps: (\S+)$"), "{t} 存在超过新鲜度阈值的间隔, 重复接收时间或序号缺失"),
    (re.compile(r"^Invalid numeric fields: (\S+)$"), "{t} 存在非数值 (NaN / Inf) 字段"),
    (re.compile(r"^session\.json count differs: (\S+): (\d+) vs (\d+)$"), "{t} 的消息数与 session.json 记录不一致 (记录 {a}, 实际 {b})"),
    (re.compile(r"^metadata\.yaml is missing"), "缺少 bag/metadata.yaml, 已按 MCAP 摘要核对消息数"),
    (re.compile(r"^metadata\.yaml is (invalid YAML|empty or has an invalid structure)"), "bag/metadata.yaml 无法解析, 已按 MCAP 摘要核对消息数"),
    (re.compile(r"^metadata\.yaml has invalid message counts"), "bag/metadata.yaml 的消息数字段无效, 已按 MCAP 摘要核对"),
    (re.compile(r"^metadata\.yaml counts differ from MCAP"), "bag/metadata.yaml 记录的消息数与 MCAP 实际不一致"),
    (re.compile(r"^Recorder reports incomplete data"), "录制器报告数据不完整, 存在错误或队列丢弃, 请查看录制元数据"),
)


def warning_zh(text: str) -> str:
    for pattern, template in _WARN_PATTERNS:
        m = pattern.search(text)
        if m:
            groups = m.groups()
            topic = groups[0] if groups and groups[0].startswith("/") else ""
            label = f"{TOPIC_LABEL.get(topic, topic)} ({topic})" if topic else ""
            return template.format(t=label, a=groups[1] if len(groups) > 2 else "", b=groups[2] if len(groups) > 2 else "")
    return text


def warnings_of(report: dict[str, Any] | None, acked: dict[str, str] | None = None, rrd_sha: str | None = None) -> list[WarningView]:
    out = []
    for i, text in enumerate((report or {}).get("warnings") or []):
        key = warning_key(i, str(text))
        out.append(WarningView(key=key, en=str(text), zh=warning_zh(str(text)),
                               acked=bool(acked and rrd_sha and acked.get(key) == rrd_sha)))
    return out


# -- detail --------------------------------------------------------------------------------


def _iso_text(text: str | None) -> str:
    return fmt.date_time(fmt.iso_to_ms(text))


def _short_iso(text: str | None) -> str:
    return fmt.short(fmt.iso_to_ms(text))


def _entries(items: list[tuple[int | None, str]]) -> list[TimelineEntryView]:
    items = sorted(items, key=lambda i: i[0] or 0)
    return [TimelineEntryView(time=fmt.date_time(at), text=text) for at, text in items]


def timeline(x: Facts, row: RecordingSummaryView) -> list[TimelineStageView]:
    s = x.session or {}
    events = list(x.src.events)
    start_ms = started_ms(x)

    seq = (x.sheet or {}).get("seq")
    where = ""
    if x.batch and not x.batch.get("imported") and seq:
        where = " · {} 第 {} 段".format(x.batch["name"], seq)
    cap_hist: list[tuple[int | None, str]] = [(start_ms, "开始录制" + where)]
    if s.get("closed_time_ns"):
        cap_hist.append((ns_to_ms(s["closed_time_ns"]), f"录制收尾 · {s.get('status')}"))
    for a in (x.sheet or {}).get("acceptances", []):
        note = f" · 备注: {a['note']}" if a.get("note") else ""
        cap_hist.append((fmt.iso_to_ms(a["at"]), f"记录单第 {a['revision']} 版 · 采集结论 {a.get('outcome') or '待补记'} · 穿戴者 {a['wearer']}{note}"))
    capture = TimelineStageView(
        key="capture", title="采集",
        state="current" if x.in_progress else "error" if x.unreadable or x.eff in ("incomplete", "unfinalized") else "done",
        time=fmt.short(start_ms), person=f"穿戴者 {row.wearer}" if row.wearer else "穿戴者 —",
        summary=row.stage_pill.text if x.in_progress else f"{row.capture_outcome}{f' · 异常标记 {row.mark_count}' if row.mark_count else ''}",
        history=_entries(cap_hist),
    )

    t = x.transfer
    job = x.transfer_job
    done_events = [e for e in events if e["kind"] == "transfer_completed"]
    tr_hist: list[tuple[int | None, str]] = []
    if t:
        tr_hist.append((fmt.iso_to_ms(t.get("started_at")), f"开始回传 · 来源 {t.get('host')}"))
        if t.get("status") == "complete":
            n = len(((t.get("source") or {}).get("files") or {}))
            tr_hist.append((fmt.iso_to_ms(t.get("completed_at")), f"回传完成 · {n} 个文件下载时已校验"))
        else:
            label = "失败" if t.get("status") == "failed" else "中断"
            tr_hist.append((fmt.iso_to_ms(t.get("started_at")), f"回传{label} · {t.get('error') or '本机暂存保留, 可续传'}"))
    for e in done_events:
        if not t:
            tr_hist.append((fmt.iso_to_ms(e["at"]), "回传完成 · 下载时已校验 (传输记录已随本机清理删除)"))
    if x.local_state == "present":
        tr_summary = "下载时已校验" if x.local_verified else "本机存在 · 未经系统回传校验"
    elif job:
        tr_summary = job.stage_text
    elif x.partial:
        tr_summary = "回传中断 · 可续传" if x.eff == "saved" else "未完成下载"
    elif done_events:
        tr_summary = "已回传 · 本机已清理"
    elif x.eff in ("incomplete", "unfinalized"):
        tr_summary = "不可回传"
    else:
        tr_summary = "待回传"
    tr_time = _short_iso(t.get("completed_at")) if t and t.get("completed_at") else (_short_iso(done_events[-1]["at"]) if done_events else "")
    transfer = TimelineStageView(
        key="transfer", title="回传",
        state="done" if x.local_state == "present" or (done_events and not x.partial) else "current" if job or x.partial else "pending",
        time=tr_time, summary=tr_summary, history=_entries(tr_hist),
    )

    q = x.qc_latest
    qc_hist = []
    for r in x.src.qc:
        ranges = f" · 时间段 {', '.join(r['ranges'])}" if r.get("ranges") else ""
        reason = f" · 原因: {r['reason']}" if r.get("reason") else ""
        qc_hist.append((fmt.iso_to_ms(r["at"]), f"第 {r['revision']} 次质检 · {qc_text(r['conclusion'])} · 质检人 {r['operator']}{ranges}{reason}"))
    for e in events:
        if e["kind"] == "redo_requested":
            qc_hist.append((fmt.iso_to_ms(e["at"]), f"已安排重采 · {e['detail'].get('reason') or ''}"))
    qc = TimelineStageView(
        key="qc", title="质检",
        state=("error" if q["conclusion"] == "rejected" else "done") if q else "current" if x.local_state == "present" and not x.legacy else "pending",
        time=_short_iso(q["at"]) if q else "", person=f"质检人 {q['operator']}" if q else "",
        summary=qc_text(q["conclusion"]) if q else "旧格式不适用" if x.legacy else "待质检" if x.local_state == "present" else "未开始",
        history=_entries(qc_hist),
    )

    on_disk = [d for d in x.src.derived if d.on_disk]
    smoothing = x.active if x.active and x.active.kind == "smooth" else None
    post = TimelineStageView(
        key="post", title="后处理", optional=True,
        state="current" if smoothing else "done" if on_disk else "pending",
        time=fmt.short(on_disk[-1].created_at) if on_disk else "",
        summary=smoothing.stage_text if smoothing else " · ".join(f"平滑 {_num(d.sigma_ms)}ms" for d in on_disk) if on_disk else "未生成 (可选)",
        history=_entries([(d.created_at, f"生成派生 {d.derived_id} · sigma {_num(d.sigma_ms)} ms, gap {_num(d.gap_ms)} ms") for d in on_disk]),
    )

    a = x.src.archive
    cleanups = [e for e in events if e["kind"] == "cleanup"]
    cleanup_texts = [CLEANUP_SCOPE_TEXT.get(e["detail"].get("scope"), "清理") for e in cleanups]
    ar_hist: list[tuple[int | None, str]] = []
    if a:
        loc = f" · 存放位置: {a['location']}" if a.get("location") else ""
        ar_hist.append((fmt.iso_to_ms(a["at"]), f"标记已归档 · 归档人 {a['operator']}{loc} (系统仅记录, 未拷贝文件)"))
    for e in cleanups:
        d = e["detail"]
        target = f" {d['target']}" if d.get("target") and d.get("target") != x.id else ""
        ar_hist.append((fmt.iso_to_ms(e["at"]), f"{CLEANUP_SCOPE_TEXT.get(d.get('scope'), '清理')}{target} · 释放 {fmt.nbytes(d.get('bytes'))}"))
    if a:
        summary = "已归档" + (" · " + a["location"] if a.get("location") else "") + (" · " + ", ".join(cleanup_texts) if cleanup_texts else "")
    else:
        summary = ", ".join(cleanup_texts) if cleanup_texts else "未归档"
    archive = TimelineStageView(
        key="archive", title="归档 / 清理", state="done" if a else "pending",
        time=_short_iso(a["at"]) if a else "", person=f"归档人 {a['operator']}" if a else "",
        summary=summary, history=_entries(ar_hist),
    )
    return [capture, transfer, qc, post, archive]


def forensic(x: Facts, ctx: Context) -> ForensicView | None:
    s = x.session or {}
    robot_path = f"{ctx.remote_root.rstrip('/')}/{x.id}"
    if x.eff == "incomplete":
        return ForensicView(
            kind="incomplete", title="保存不完整 (incomplete)", error=s.get("error"), missing=list(s.get("missing_topics") or []),
            queue_dropped=s.get("queue_dropped"),
            note="该录制收尾时被录制器判为不完整, 仅已保存 (saved) 的录制可回传.",
            steps=[
                f"保留板端目录 {robot_path}, 不要在板端直接移动或改名.",
                "在板端查看采集日志 (录制器 capture_recorder 输出) 中该时刻前后的报错, 定位缺失话题的来源设备.",
                "如需留档, 另行复制到 recordings/raw/ 之外的目录 (例如 ~/forensics/), 不要放回 raw/.",
                "取证完成或确认废弃后, 可从\"清理…\"删除板端副本 (确认页须勾选\"已取证或确认废弃\").",
            ],
        )
    if x.eff == "unfinalized":
        raw = x.src.local.raw if x.src.local else None
        location, path = ("板端", robot_path) if x.robot else ("本机", str(raw.path) if raw else "")
        return ForensicView(
            kind="unfinalized", title="未正常收尾", error=s.get("error"), queue_dropped=s.get("queue_dropped"),
            note="session.json 停留在录制中 (status=recording, closed_time_ns 为空), 当前探针未显示正在录制这一段. "
                 "录制进程曾被强杀或断电, 数据可能缺少文件尾. 系统不提供删除.",
            steps=[
                f"保留{location}目录 {path}.",
                "查看采集日志与系统日志, 确认中断时刻与原因 (断电, 进程被结束等).",
                "如需留档, 另行复制到 recordings/raw/ 之外的目录; MCAP 缺少文件尾时需用 mcap 工具恢复后再分析.",
                f"处理完毕后由管理员在{location}人工删除该目录, 刷新列表即可消失.",
            ],
        )
    if x.unreadable:
        raw = x.src.local.raw if x.src.local else None
        return ForensicView(
            kind="corrupted", title="元数据损坏", error=(raw.parse_error if raw else None) or "session.json 无法读取",
            note="session.json 无法解析, 系统无法判断录制是否已结束, 因此禁止回传与清理.",
            steps=[
                f"在本机路径 {ctx.local_root / 'raw' / x.id}/ 中人工检查 session.json 与 bag/ 内容.",
                "如板端仍保留该录制, 可与板端副本比对; 确认废弃后由管理员人工删除.",
            ],
        )
    return None


def machine(x: Facts) -> MachineMetaView | None:
    s = x.session
    if not s or s.get("_from_listing"):
        return None
    topics = list(s.get("topics") or [])
    counts = s.get("message_counts") or {}
    missing = list(s.get("missing_topics") or [])
    closed = s.get("closed_time_ns")
    ego = s.get("ego") if s.get("ego_enabled") else None
    return MachineMetaView(
        schema_version=s.get("schema_version"),
        started_at=fmt.precise(ns_to_ms(s.get("start_time_ns"))),
        closed_at=fmt.precise(ns_to_ms(closed)),
        start_time_ns=str(s.get("start_time_ns") or ""),
        closed_time_ns=str(closed) if closed else None,
        duration_s=duration_s(s),
        total_bytes=total_bytes(x),
        ego_enabled=bool(s.get("ego_enabled")),
        ego=EgoInfoView(**{k: ego.get(k) for k in EgoInfoView.model_fields if k in ego}) if isinstance(ego, dict) else None,
        queue_dropped=int(s.get("queue_dropped") or 0),
        counts_final=bool(closed),
        status=str(s.get("status")),
        error=s.get("error"),
        missing_topics=missing,
        expected=len(topics),
        topic_counts=[
            TopicCountView(topic=t, count=int(counts.get(t) or 0), missing=t in missing, ego=t in EGO_TOPICS) for t in topics
        ],
        timezone=str(s.get("timezone") or ""),
        timestamp_source=str(s.get("timestamp_source") or ""),
    )


def transfer_info(x: Facts) -> TransferInfoView | None:
    t = x.transfer
    if not t:
        return None
    files = ((t.get("source") or {}).get("files") or {})
    status = str(t.get("status"))
    return TransferInfoView(
        status=status,
        status_text={"complete": "下载时已校验", "interrupted": "回传中断", "failed": "回传失败", "transferring": "传输中"}.get(status, status),
        source_host=str(t.get("host") or ""),
        remote_root=str(t.get("remote_root") or ""),
        completed_at=_iso_text(t.get("completed_at")),
        file_count=len(files),
        files=[TransferFileView(path=p, bytes=int(v.get("bytes") or 0), sha256=str(v.get("sha256") or "")) for p, v in sorted(files.items())],
    )


def replay_summary(x: Facts, report: dict[str, Any] | None) -> ReplaySummaryView:
    if not x.replay_valid or report is None:
        building = x.active if x.active and x.active.kind == "replay_build" else None
        status = "building" if building else "stale" if x.replay else "none"
        text = building.stage_text if building else "旧格式不支持回放" if x.legacy else "缓存已失效, 打开回放时重建" if x.replay else "未生成"
        return ReplaySummaryView(status=status, status_text=text)  # type: ignore[arg-type]
    cache = x.src.local.replay if x.src.local else None
    built = None
    if cache:
        try:
            built = fmt.date_time(int((cache.path / "replay.rrd").stat().st_mtime * 1000))
        except OSError:
            built = None
    topics = report.get("topics") or {}
    listed = set((x.session or {}).get("topics") or [])
    return ReplaySummaryView(
        status="complete", status_text="已生成", built_at=built, rrd_bytes=report.get("rrd_bytes"),
        warnings=warnings_of(report),
        brief=[
            TopicBriefView(topic=t, hz=_round(v.get("rate_hz")), max_gap=_round(v.get("max_interval_ms")))
            for t, v in topics.items() if (t in listed or (v or {}).get("count"))
        ],
    )


def _round(v: Any, digits: int = 1) -> float | None:
    return round(float(v), digits) if isinstance(v, (int, float)) else None


def sheet_info(x: Facts) -> SheetInfoView:
    s = x.sheet
    deferred = is_pending_deferred(x)
    blocked = (
        "该段正在采集页验收, 请在采集页完成" if s and s.get("status") == "pending_accept"
        else "录制尚未结束" if x.in_progress
        else "元数据损坏" if x.unreadable
        else "无原始数据, 无法补记" if not x.has_copy and s is None
        else None
    )
    revisions = [
        SheetRevisionView(revision=a["revision"], outcome=a.get("outcome"), wearer=a["wearer"], note=a.get("note") or "", time=_iso_text(a["at"]))
        for a in reversed((s or {}).get("acceptances", []))
    ]
    return SheetInfoView(
        has_sheet=s is not None,
        batch=None if not x.batch or x.batch.get("imported") else x.batch["name"],
        task=task_name(x), trial=bool((x.batch or {}).get("trial")), wearer=wearer(x), device=device_label(x),
        run_id=(s or {}).get("run_id"), config_hash=(s or {}).get("config_hash"),
        outcome=capture_outcome(x), note=(x.acc or {}).get("note") or "",
        field_redo=bool(s and s.get("status") == "redo"),
        marks=marks(x), revisions=revisions,
        mode=None if blocked else ("fill" if deferred else "revise"),  # type: ignore[arg-type]
        blocked_reason=blocked,
        defaults=SheetDefaultsView(
            outcome=(x.acc or {}).get("outcome") or "成功", wearer=wearer(x) or "", note=(x.acc or {}).get("note") or "",
        ),
    )


def derived_details(x: Facts) -> list[DerivedDetailView]:
    out = []
    acts = derived_actions(x)
    for d in x.src.derived:
        if not d.on_disk:
            continue
        joints = []
        for j in d.joints:
            try:
                joints.append(JointMetricView(**{k: j[k] for k in JointMetricView.model_fields}))
            except (KeyError, TypeError, ValueError):
                continue
        out.append(DerivedDetailView(
            id=d.derived_id, sigma_ms=d.sigma_ms, gap_ms=d.gap_ms, bytes=d.bytes, created_at=fmt.date_time(d.created_at),
            joints=joints, path=str(d.path), actions=acts,
        ))
    return out


def paths(x: Facts, ctx: Context) -> list[PathView]:
    out: list[PathView] = []
    local = x.src.local
    root = ctx.local_root
    if x.robot:
        out.append(PathView(key="robot", label="板端", path=f"{ctx.remote_root.rstrip('/')}/{x.id}",
                            bytes=(x.src.remote or {}).get("bytes")))
    if local and local.raw:
        out.append(PathView(key="raw", label="本机 raw/", path=str(root / "raw" / x.id), bytes=local.raw.bytes))
    if local and local.incoming_bytes is not None:
        out.append(PathView(key="incoming", label="本机暂存", path=str(root / ".incoming" / x.id), bytes=local.incoming_bytes))
    if local and local.replay:
        out.append(PathView(key="replay", label="回放缓存", path=str(root / "replay" / x.id), bytes=local.replay.rrd_bytes))
    if local and local.transfer is not None:
        tpath = root / "transfers" / f"{x.id}.json"
        try:
            size = tpath.stat().st_size
        except OSError:
            size = None
        out.append(PathView(key="transfer", label="传输记录", path=str(tpath), bytes=size))
    for d in x.src.derived:
        if d.on_disk:
            out.append(PathView(key=f"derived-{d.derived_id}", label="派生", path=str(d.path), bytes=d.bytes))
    return out


def detail(x: Facts, ctx: Context, report: dict[str, Any] | None) -> RecordingDetailView:
    row = summarize(x, ctx)
    if x.session and not x.session.get("_from_listing"):
        missing_reason = None
    elif x.unreadable:
        missing_reason = "session.json 无法解析"
    elif x.cache_only:
        missing_reason = "无原始数据, 仅有回放缓存"
    elif x.robot:
        missing_reason = "仅板端有该录制, 机器元数据回传后可查看完整明细"
    else:
        missing_reason = "本机与板端均无副本, 机器元数据不可读"
    return RecordingDetailView(
        **row.model_dump(),
        started_text=fmt.date_time(row.started_at),
        timeline=timeline(x, row),
        forensic=forensic(x, ctx),
        machine=machine(x),
        machine_missing_reason=missing_reason,
        transfer_info=transfer_info(x),
        replay_summary=replay_summary(x, report),
        sheet=sheet_info(x),
        derived_details=derived_details(x),
        paths=paths(x, ctx),
    )


def anchor_from(x: Facts) -> dict[str, Any]:
    """Anchor segment fields taken from session.json when a sheet is filled in for the first time."""
    s = x.session or {}
    return {
        "request_id": s.get("request_id") or "",
        "result": s.get("status") or "saved",
        "counts_final": bool(s.get("closed_time_ns")),
        "missing_topics": list(s.get("missing_topics") or []),
        "duration_s": duration_s(s) or 0.0,
    }


def derived_info(derived_id: str, path: Path, report: dict[str, Any] | None, nbytes: int | None,
                 registered: dict[str, Any] | None, on_disk: bool) -> Any:
    from .rules import DerivedInfo

    params = (registered or {}).get("params") or {}
    created = fmt.iso_to_ms((registered or {}).get("created_at"))
    if created is None and on_disk:
        try:
            created = int(path.stat().st_mtime * 1000)
        except OSError:
            created = None
    return DerivedInfo(
        derived_id=derived_id, bytes=nbytes, created_at=created,
        sigma_ms=(report or {}).get("sigma_ms", params.get("sigma_ms")),
        gap_ms=(report or {}).get("gap_ms", params.get("gap_ms")),
        joints=list((report or {}).get("joints") or []), path=path, registered=registered is not None, on_disk=on_disk,
    )
