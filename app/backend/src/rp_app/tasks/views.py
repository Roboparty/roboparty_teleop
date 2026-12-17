"""B11 pure view derivations (tasks.md §2.2 - §2.4): progress, status, flags, ordering, primary button.

Every function here is pure: inputs are mirror rows (from `AppStore.task_progress_rows`), a
`CurrentBatch` summary of B6's in-memory batch, and the current local time. Nothing reads the
store or the clock, so the rules are directly unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlparse

from ..contracts import (
    SyncView,
    TaskBatchRowView,
    TaskCardView,
    TaskDetailView,
    TaskDueView,
    TaskFlagView,
    TaskOrderView,
    TaskPrimaryView,
    TaskPriorityView,
    TaskProgressLabelsView,
    TaskProgressView,
    TaskReferenceView,
    TaskReportView,
    TaskRequirementView,
    TaskSecondaryActionView,
    TaskStatusView,
)

WEEKDAYS = "一二三四五六日"
DEVICE_LABELS = {"pnlink": "PN-Link", "pico": "PICO"}
HANDS_LABELS = {"both": "双手", "left": "左手", "right": "右手"}
PRIORITY_LABELS = {"high": "高", "normal": "中", "low": "低"}
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
STATUS_LABELS = {
    "not_started": "待开始",
    "in_progress": "进行中",
    "paused": "已暂停",
    "completed": "已采完",
    "cancelled": "已取消",
}
OPEN_BATCH_STATES = ("draft", "open", "ending")


@dataclass(frozen=True)
class CurrentBatch:
    """The B6 batch that is not closed yet, as far as B11 cares."""

    id: str
    name: str
    state: str
    task_id: str | None
    trial: bool
    valid: int
    code: str | None = None
    started_at: str | None = None
    wearer: str = ""

    def binds(self, task_id: str) -> bool:
        return bool(self.task_id == task_id and not self.trial and self.state in OPEN_BATCH_STATES)

    @property
    def started(self) -> bool:
        return self.state in ("open", "ending")


# -- time helpers ---------------------------------------------------------------


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.astimezone()


def local(value: str | None) -> datetime | None:
    dt = parse_iso(value)
    return dt.astimezone() if dt else None


def fmt_hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def fmt_mmdd_hhmm(dt: datetime) -> str:
    return dt.strftime("%m-%d %H:%M")


def fmt_cache_time(dt: datetime, now: datetime) -> str:
    """`HH:mm` on the same day, `MM-DD HH:mm` across days (tasks.md §5.3)."""
    return fmt_hhmm(dt) if dt.date() == now.date() else fmt_mmdd_hhmm(dt)


def fmt_dt(value: str | None) -> str:
    dt = local(value)
    return fmt_mmdd_hhmm(dt) if dt else "—"


# -- §2.2 progress ----------------------------------------------------------------


def progress_for(row: dict[str, Any], batch: CurrentBatch | None) -> TaskProgressView:
    target = int(row["target"])
    platform = int(row["platform_done"])
    pending = int(row.get("pending", 0))
    rejected = int(row.get("rejected", 0)) if row["source"] == "platform" else 0
    current = batch.valid if batch is not None and batch.binds(row["id"]) else 0
    settled = platform + pending
    done = min(target, settled + current)
    return TaskProgressView(
        platform=platform,
        pending=pending,
        rejected=rejected,
        current=current,
        settled=settled,
        done=done,
        remaining=max(0, target - done),
    )


# -- §2.3 status, flags, tabs, ordering -----------------------------------------------


def status_for(row: dict[str, Any], progress: TaskProgressView) -> TaskStatusView:
    platform_status = row["status"]
    if platform_status == "cancelled" or (row["source"] == "platform" and not row["assigned"]):
        sid = "cancelled"
    elif platform_status == "completed" or progress.settled >= int(row["target"]):
        sid = "completed"
    elif platform_status == "paused":
        sid = "paused"
    elif progress.done > 0:
        sid = "in_progress"
    else:
        sid = "not_started"
    return TaskStatusView(id=sid, label=STATUS_LABELS[sid])  # type: ignore[arg-type]


def due_for(row: dict[str, Any], status: TaskStatusView, today: date, due_soon_days: int = 1) -> TaskDueView | None:
    raw = row.get("due_date")
    if not raw:
        return None
    try:
        due = date.fromisoformat(raw)
    except ValueError:
        return None
    days = (due - today).days
    # Only collectable tasks are overdue / due soon; paused tasks cannot be collected, so they carry
    # neither flag (keeps the card tags and the summary filter counts on the same basis, tasks.md §2.3).
    open_ = status.id not in ("completed", "cancelled", "paused")
    return TaskDueView(
        date=raw,
        short=due.strftime("%m-%d"),
        long=f"{due.isoformat()} (周{WEEKDAYS[due.weekday()]})",
        overdue=open_ and days < 0,
        overdue_days=max(0, -days),
        soon=open_ and 0 <= days <= due_soon_days,
    )


def flags_for(
    row: dict[str, Any], status: TaskStatusView, due: TaskDueView | None, current: bool
) -> list[TaskFlagView]:
    flags: list[TaskFlagView] = []
    if current:
        flags.append(TaskFlagView(id="current", label="当前批次", tone="brand"))
    if row["source"] == "local":
        flags.append(TaskFlagView(id="local", label="本地任务", tone="neutral"))
    if status.id in ("paused", "cancelled"):
        flags.append(TaskFlagView(id=status.id, label=status.label, tone="neutral"))
    if status.id == "completed":
        flags.append(TaskFlagView(id="completed", label="已采完", tone="ok"))
    if due is not None and due.overdue:
        flags.append(TaskFlagView(id="overdue", label="已逾期", tone="warn"))
    if due is not None and due.soon:
        flags.append(TaskFlagView(id="due_soon", label="今明截止", tone="warn-soft"))
    if row.get("priority") == "high":
        flags.append(TaskFlagView(id="high", label="高优先", tone="priority"))
    if row["source"] == "platform":
        queued, failed, rejected = (int(row.get(k, 0)) for k in ("n_queued", "n_failed", "n_rejected"))
        if queued or failed or rejected:
            flags.append(TaskFlagView(
                id="report",
                label="平台拒收" if rejected else "待上报",
                tone="warn" if (failed or rejected) else "neutral",
            ))
    return flags


def tab_for(status: TaskStatusView) -> str:
    if status.id == "completed":
        return "done"
    if status.id == "cancelled":
        return "none"
    return "todo"


def card_for(
    row: dict[str, Any], batch: CurrentBatch | None, now: datetime, *, due_soon_days: int = 1
) -> TaskCardView:
    progress = progress_for(row, batch)
    status = status_for(row, progress)
    due = due_for(row, status, now.date(), due_soon_days)
    current = batch is not None and batch.binds(row["id"])
    assigned_by = row.get("assigned_by") or ("本机" if row["source"] == "local" else "")
    return TaskCardView(
        id=row["id"],
        source=row["source"],
        code=row["code"],
        title=row["title"],
        target=int(row["target"]),
        assigned_by=assigned_by,
        progress=progress,
        status=status,
        due=due,
        flags=flags_for(row, status, due, current),
        tab=tab_for(status),  # type: ignore[arg-type]
        current=current,
        search_text=" ".join(filter(None, (row["title"], row["code"], assigned_by))).lower(),
    )


def _todo_key(card: TaskCardView, row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        0 if card.current else 1,
        PRIORITY_RANK.get(row.get("priority") or "normal", 1),
        row.get("due_date") or "9999-12-31",
        row.get("assigned_at") or row.get("created_at") or "",
        card.id,
    )


def completed_at(row: dict[str, Any]) -> str:
    return row.get("completed_at") or row.get("last_closed_at") or row.get("synced_at") or row.get("created_at") or ""


def order_for(cards: list[TaskCardView], rows: dict[str, dict[str, Any]]) -> TaskOrderView:
    todo = sorted((c for c in cards if c.tab == "todo"), key=lambda c: _todo_key(c, rows[c.id]))
    done = sorted(
        (c for c in cards if c.tab == "done"),
        key=lambda c: (parse_iso(completed_at(rows[c.id])) or datetime.min.astimezone(), c.id),
        reverse=True,
    )
    cancelled = sorted((c for c in cards if c.tab == "none"), key=lambda c: _todo_key(c, rows[c.id]))
    return TaskOrderView(
        todo=[c.id for c in todo],
        done=[c.id for c in done],
        all=[c.id for c in (*todo, *done, *cancelled)],
    )


# -- §2.4 selectability & primary button -------------------------------------------------


def selection_block(row: dict[str, Any] | None, status: TaskStatusView | None) -> tuple[str, str, int] | None:
    """(code, problem, http status) when the task itself cannot be selected (rows 2-4 of §2.4)."""
    if row is None or status is None:
        return ("TASK_NOT_FOUND", "该任务不存在或已不再分配给你.", 404)
    if status.id == "completed":
        settled = int(row.get("platform_done", 0)) + int(row.get("pending", 0))
        if settled >= int(row["target"]):
            return ("TASK_COMPLETED", f"该任务已采满 {row['target']} 段.", 409)
        return ("TASK_COMPLETED", "该任务已在任务平台标为完成, 不需要再采集.", 409)
    if status.id == "cancelled":
        return ("TASK_CANCELLED", "该任务已在任务平台取消, 不能再采集. 如有疑问请联系分配人.", 409)
    if status.id == "paused":
        return ("TASK_PAUSED", "该任务已在任务平台暂停, 恢复后才能采集.", 409)
    return None


def primary_for(
    card: TaskCardView,
    row: dict[str, Any],
    batch: CurrentBatch | None,
    *,
    is_operator: bool,
) -> TaskPrimaryView:
    if card.current:
        return TaskPrimaryView(label="回到采集", action="goto_capture", enabled=True)
    # The label is always the action ("去采集" / "回到采集"); a blocked task only disables it and
    # explains why. The task state is carried by the status tag, never by the button (tasks.md §2.4).
    block = selection_block(row, card.status)
    if block is not None:
        return TaskPrimaryView(label="去采集", action="select", enabled=False, reason=block[1])
    if batch is not None and batch.started:
        other = "体验一段" if batch.trial else (batch.code or "其他任务")
        return TaskPrimaryView(
            label="去采集",
            action="select",
            enabled=False,
            reason=f"当前批次 {batch.name} 正在采集 {other}. 结束该批次后才能换任务.",
            secondary=TaskSecondaryActionView(label="回到采集"),
        )
    if not is_operator:
        return TaskPrimaryView(
            label="去采集",
            action="select",
            enabled=False,
            reason='只读观看: 点顶部 "接管操作" 后可选择任务.',
            secondary=TaskSecondaryActionView(label="查看采集页"),
        )
    return TaskPrimaryView(label="去采集", action="select", enabled=True)


# -- detail sections --------------------------------------------------------------------


def requirements_for(
    row: dict[str, Any], due: TaskDueView | None, *, assigned_by: str = "", assigned_at: str = ""
) -> list[TaskRequirementView]:
    """3 x 3 legend: recording code first (copyable), assignment last; the detail hero has no sub line."""
    req = row.get("requirements") or {}
    device = req.get("device")
    hands = req.get("hands")
    max_sec = req.get("max_sec")
    priority = row.get("priority") or "normal"
    due_extra = None
    if due is not None and due.overdue:
        due_extra = f"已逾期 {due.overdue_days} 天"
    elif due is not None and due.soon:
        due_extra = "今明截止"
    return [
        TaskRequirementView(key="code", label="录制代号", value=row["code"]),
        TaskRequirementView(key="device", label="输入设备", value=DEVICE_LABELS.get(device, "不限"), value_id=device or "any"),
        TaskRequirementView(key="hands", label="操作手", value=HANDS_LABELS.get(hands, "—"), value_id=hands),
        TaskRequirementView(key="max_sec", label="单段上限", value=f"{max_sec} 秒" if max_sec else "不限"),
        TaskRequirementView(key="scene", label="场景", value=req.get("scene") or "—"),
        TaskRequirementView(
            key="due",
            label="截止日期",
            value=due.long if due else "—",
            tone="warn" if due_extra else None,
            extra=due_extra,
        ),
        TaskRequirementView(key="priority", label="优先级", value=PRIORITY_LABELS.get(priority, "中"), value_id=priority),
        TaskRequirementView(key="assigned_by", label="分配人", value=assigned_by or "—"),
        TaskRequirementView(key="assigned_at", label="分配时间", value=assigned_at or "—"),
    ]


def references_for(row: dict[str, Any]) -> list[TaskReferenceView]:
    out: list[TaskReferenceView] = []
    for ref in row.get("references") or []:
        url = str(ref.get("url") or "")
        out.append(TaskReferenceView(
            kind=str(ref.get("kind") or "link"),
            name=str(ref.get("name") or url),
            url=url,
            host=urlparse(url).hostname or "",
        ))
    return out


def report_view(source: str, batch_row: dict[str, Any], now: datetime) -> TaskReportView:
    if source == "local":
        return TaskReportView(state="local", label="本地任务, 无需上报")
    state = batch_row.get("report_state")
    rid = batch_row.get("report_id")
    error = (batch_row.get("last_error") or "").rstrip(". ")
    if state == "acked":
        return TaskReportView(state="acked", label=f"已上报 {fmt_dt(batch_row.get('acked_at'))}", tone="ok", report_id=rid)
    if state == "pending":
        return TaskReportView(state="pending", label="待上报", title="排队中, 稍后自动上报.", report_id=rid)
    if state == "sending":
        return TaskReportView(state="sending", label="上报中…", report_id=rid)
    if state == "failed":
        nxt = local(batch_row.get("next_attempt_at"))
        when = fmt_cache_time(nxt, now) if nxt else "稍后"
        return TaskReportView(
            state="failed",
            label="上报失败, 自动重试中",
            tone="warn",
            title=f"{error or '任务平台无法连接'}. 已重试 {int(batch_row.get('attempts') or 1)} 次, 下次重试 {when}.",
            report_id=rid,
        )
    if state == "rejected":
        return TaskReportView(
            state="rejected",
            label="平台拒收",
            tone="err",
            title=f"{error or '任务平台拒收'}. 请联系采集负责人, 平台调整后可重新上报.",
            report_id=rid,
        )
    return TaskReportView(state="none", label="—")


def batch_rows_for(
    row: dict[str, Any],
    batch_rows: list[dict[str, Any]],
    batch: CurrentBatch | None,
    now: datetime,
    *,
    is_operator: bool,
) -> list[TaskBatchRowView]:
    rows: list[TaskBatchRowView] = []
    if batch is not None and batch.binds(row["id"]):
        rows.append(TaskBatchRowView(
            batch_id=batch.id,
            name=batch.name,
            current=True,
            live=batch.started,
            started_at=fmt_dt(batch.started_at) if batch.started else "未开始",
            wearer=batch.wearer,
            valid=batch.valid,
            report=TaskReportView(state="current" if batch.started else "draft", label="采集中" if batch.started else "草稿"),
        ))
    for b in batch_rows:
        report = report_view(row["source"], b, now)
        frozen = b.get("valid_count")
        rows.append(TaskBatchRowView(
            batch_id=b["id"],
            name=b["name"],
            started_at=fmt_dt(b.get("started_at")),
            wearer=b.get("wearer") or "",
            valid=int(frozen) if (row["source"] == "platform" and frozen is not None) else int(b.get("valid") or 0),
            report=report,
            retry_enabled=report.state == "rejected" and is_operator,
            data_href=f"/data?batch={quote(b['name'])}",
        ))
    return rows


def detail_for(
    row: dict[str, Any],
    batch_rows: list[dict[str, Any]],
    batch: CurrentBatch | None,
    now: datetime,
    *,
    is_operator: bool,
    sync: SyncView,
    due_soon_days: int = 1,
) -> TaskDetailView:
    card = card_for(row, batch, now, due_soon_days=due_soon_days)
    local_task = row["source"] == "local"
    priority = row.get("priority") or "normal"
    assigned_at = fmt_dt(row.get("assigned_at") or row.get("created_at"))
    return TaskDetailView(
        **card.model_dump(),
        assigned_at=assigned_at,
        priority=TaskPriorityView(id=priority, label=PRIORITY_LABELS.get(priority, "中")),  # type: ignore[arg-type]
        requirements=requirements_for(row, card.due, assigned_by=card.assigned_by, assigned_at=assigned_at),
        instruction=row.get("instruction") or "",
        references=references_for(row),
        references_offline=sync.state in ("offline", "stale") or (sync.state == "expired"),
        note=row.get("note") or "",
        batches=batch_rows_for(row, batch_rows, batch, now, is_operator=is_operator),
        primary=primary_for(card, row, batch, is_operator=is_operator),
        stale=sync.state == "stale",
        progress_labels=TaskProgressLabelsView(
            platform="本地累计" if local_task else "平台已结算",
            pending="本机已结算" if local_task else "本机待上报",
        ),
        progress_help=(
            "本地任务保留升级前累计, 无需上报; 当前批次在批次结束后计入."
            if local_task
            else "平台已结算包含其他采集电脑上报的段; 当前批次在批次结束后计入."
        ),
    )


# -- §5.3 sync status -----------------------------------------------------------------------


def sync_view(
    sync: dict[str, Any],
    account_state: str,
    now: datetime,
    *,
    stale_after_s: float,
    interval_s: float = 300.0,
) -> SyncView:
    last = local(sync.get("last_success_at"))
    last_iso = sync.get("last_success_at")
    cache = fmt_cache_time(last, now) if last else ""
    state = sync.get("state") or "syncing"
    message = (sync.get("last_error") or "").rstrip(". ")
    if account_state == "signed_out":
        return SyncView(state="signed_out", text="未登录", tone="muted", title="未登录, 无法获取分配给你的任务.", last_success_at=last_iso)
    if account_state == "expired":
        text = f"登录已过期 · 使用 {cache} 的缓存" if cache else "登录已过期"
        return SyncView(state="expired", text=text, tone="warn", title="登录已过期, 任务同步与上报已暂停. 重新登录后自动恢复.", last_success_at=last_iso)
    if state == "syncing":
        return SyncView(state="syncing", text="同步中…", tone="muted", title="正在从任务平台获取任务.", last_success_at=last_iso)
    if state == "ok" and last:
        minutes = max(1, round(interval_s / 60))
        return SyncView(
            state="ok",
            text=f"已同步 {fmt_hhmm(last)}",
            tone="ok",
            title=f"上次同步 {fmt_mmdd_hhmm(last)}. 每 {minutes} 分钟自动同步.",
            last_success_at=last_iso,
        )
    word = "离线" if state == "offline" else "同步失败"
    reason = message or ("任务平台无法连接" if state == "offline" else "任务平台返回的数据无法识别")
    if last is None:
        return SyncView(
            state="offline" if state == "offline" else "error",
            text=f"{word} · 尚未获取任务",
            tone="warn",
            title=f"{reason}. 还没有成功同步过任务, 恢复网络后自动重试; 可以先体验一段.",
        )
    age_s = (now - last).total_seconds()
    if age_s >= stale_after_s:
        hours = int(age_s // 3600)
        return SyncView(
            state="stale",
            text=f"任务信息已 {hours} 小时未更新",
            tone="err",
            title=f"{reason}. 任务列表来自 {cache} 的缓存, 要求可能已在平台更新. 请尽快恢复网络或联系采集负责人确认.",
            last_success_at=last_iso,
        )
    return SyncView(
        state="offline" if state == "offline" else "error",
        text=f"{word} · 使用 {cache} 的缓存",
        tone="warn",
        title=f"{reason}. 任务列表来自 {cache} 的缓存, 可以继续采集已缓存的任务; 批次结果会在恢复后自动上报.",
        last_success_at=last_iso,
    )


def backoff_s(attempts: int, sequence: tuple[float, ...]) -> float:
    """`attempts` failures so far (≥ 1) → seconds until the next try; the last step repeats forever."""
    if not sequence:
        return 900.0
    return sequence[min(max(attempts, 1) - 1, len(sequence) - 1)]


def utc_iso(dt: datetime) -> str:
    """UTC ISO timestamp; outbox times are compared as strings in SQL, so they share one zone."""
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def add_seconds_iso(now: datetime, seconds: float) -> str:
    return utc_iso(now + timedelta(seconds=seconds))
