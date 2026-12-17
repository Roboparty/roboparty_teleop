"""B11 pure view rules (tasks.md §2.2 - §2.4, §5.3)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest

from rp_app.tasks import views
from rp_app.tasks.views import CurrentBatch

NOW = datetime(2026, 12, 14, 15, 30).astimezone()


def row(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "tk_1", "source": "platform", "platform_task_id": "t_1", "account_id": "op", "assigned": True,
        "active": True, "code": "pick_cup", "title": "抓取水杯", "status": "active", "target": 60,
        "platform_done": 20, "priority": "normal", "due_date": None, "requirements": {}, "instruction": "",
        "references": [], "note": "", "assigned_by": "王组长", "assigned_at": "2026-12-08T10:00:00+08:00",
        "completed_at": None, "remote_revision": 1, "synced_at": None, "created_at": "2026-12-08T00:00:00+00:00",
        "pending": 0, "rejected": 0, "n_queued": 0, "n_failed": 0, "n_rejected": 0, "n_batches": 0,
        "last_closed_at": None,
    }
    return {**base, **fields}


def batch(**fields: Any) -> CurrentBatch:
    base: dict[str, Any] = {"id": "b1", "name": "20261214-下午", "state": "draft", "task_id": None, "trial": False, "valid": 0}
    return CurrentBatch(**{**base, **fields})


# -- §2.2 progress ---------------------------------------------------------------------


def test_progress_adds_pending_excludes_rejected_and_caps_done() -> None:
    p = views.progress_for(row(platform_done=20, pending=4, rejected=5), batch(task_id="tk_1", state="open", valid=3))
    assert (p.platform, p.pending, p.rejected, p.settled, p.current, p.done, p.remaining) == (20, 4, 5, 24, 3, 27, 33)
    capped = views.progress_for(row(target=25, platform_done=24), batch(task_id="tk_1", state="open", valid=3))
    assert (capped.done, capped.remaining) == (25, 0)


def test_current_batch_counts_only_when_bound_and_not_trial() -> None:
    assert views.progress_for(row(), batch(task_id="other", valid=5)).current == 0
    assert views.progress_for(row(), batch(task_id="tk_1", trial=True, valid=5)).current == 0
    assert views.progress_for(row(), batch(task_id="tk_1", state="closed", valid=5)).current == 0


def test_local_task_progress_never_shows_rejected() -> None:
    p = views.progress_for(row(source="local", platform_done=24, pending=4, rejected=9), None)
    assert (p.settled, p.rejected) == (28, 0)


# -- §2.3 status, flags, due -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"status": "cancelled"}, "cancelled"),
        ({"assigned": False}, "cancelled"),
        ({"status": "completed", "platform_done": 0}, "completed"),
        ({"platform_done": 50, "pending": 10}, "completed"),
        ({"status": "paused"}, "paused"),
        ({"platform_done": 1}, "in_progress"),
        ({"platform_done": 0}, "not_started"),
    ],
)
def test_status_order(fields: dict[str, Any], expected: str) -> None:
    r = row(**fields)
    assert views.status_for(r, views.progress_for(r, None)).id == expected


def test_cancelled_wins_over_completed_and_withdrawn_local_is_not_cancelled() -> None:
    r = row(status="cancelled", platform_done=60)
    assert views.status_for(r, views.progress_for(r, None)).id == "cancelled"
    local = row(source="local", assigned=False, platform_done=1)
    assert views.status_for(local, views.progress_for(local, None)).id == "in_progress"


@pytest.mark.parametrize(
    ("offset", "overdue", "soon", "days"),
    [(-1, True, False, 1), (0, False, True, 0), (1, False, True, 0), (2, False, False, 0)],
)
def test_due_boundaries_by_calendar_day(offset: int, overdue: bool, soon: bool, days: int) -> None:
    today = date(2026, 12, 31)
    due_date = (today + timedelta(days=offset)).isoformat()
    status = views.status_for(row(), views.progress_for(row(), None))
    due = views.due_for(row(due_date=due_date), status, today)
    assert due is not None
    assert (due.overdue, due.soon, due.overdue_days) == (overdue, soon, days)


def test_due_crosses_month_and_shows_weekday() -> None:
    status = views.status_for(row(), views.progress_for(row(), None))
    due = views.due_for(row(due_date="2027-01-01"), status, date(2026, 12, 31))
    assert due is not None and due.soon and due.short == "01-01" and due.long == "2027-01-01 (周五)"


@pytest.mark.parametrize("platform_status", ["completed", "cancelled", "paused"])
def test_only_collectable_tasks_are_overdue_or_due_soon(platform_status: str) -> None:
    for due_date in ("2026-12-01", "2026-12-14"):
        r = row(due_date=due_date, status=platform_status)
        status = views.status_for(r, views.progress_for(r, None))
        due = views.due_for(r, status, date(2026, 12, 14))
        assert due is not None and not due.overdue and not due.soon


def test_flags_in_priority_order() -> None:
    r = row(source="platform", status="active", priority="high", due_date="2026-12-13", n_failed=1)
    card = views.card_for(r, batch(task_id="tk_1", state="open"), NOW)
    assert [f.id for f in card.flags] == ["current", "overdue", "high", "report"]
    paused = views.card_for({**r, "status": "paused"}, batch(task_id="tk_1", state="open"), NOW)
    assert [f.id for f in paused.flags] == ["current", "paused", "high", "report"]
    assert card.flags[-1].tone == "warn" and card.flags[-1].label == "待上报"


def test_report_flag_labels_rejection() -> None:
    card = views.card_for(row(n_queued=1, n_rejected=1), None, NOW)
    flag = next(f for f in card.flags if f.id == "report")
    assert (flag.label, flag.tone) == ("平台拒收", "warn")
    queued = next(f for f in views.card_for(row(n_queued=2), None, NOW).flags if f.id == "report")
    assert (queued.label, queued.tone) == ("待上报", "neutral")


def test_local_task_has_local_flag_and_no_report_flag() -> None:
    card = views.card_for(row(source="local", n_queued=3), None, NOW)
    assert [f.id for f in card.flags] == ["local"]


def test_ordering_current_priority_due_assigned() -> None:
    rows = {
        r["id"]: r
        for r in (
            row(id="a", priority="normal", due_date="2026-12-20", assigned_at="2026-12-01T00:00:00Z"),
            row(id="b", priority="high", due_date=None),
            row(id="c", priority="high", due_date="2026-12-30"),
            row(id="d", priority="low"),
            row(id="e", priority="normal", due_date="2026-12-20", assigned_at="2026-11-01T00:00:00Z"),
            row(id="done1", status="completed", completed_at="2026-12-10T00:00:00Z"),
            row(id="done2", status="completed", completed_at="2026-12-12T00:00:00Z"),
            row(id="gone", status="cancelled"),
        )
    }
    current = batch(task_id="d")
    cards = [views.card_for(r, current, NOW) for r in rows.values()]
    order = views.order_for(cards, rows)
    assert order.todo == ["d", "c", "b", "e", "a"]
    assert order.done == ["done2", "done1"]
    assert order.all == [*order.todo, "done2", "done1", "gone"]


# -- §2.4 primary button ---------------------------------------------------------------------


def primary(r: dict[str, Any], b: CurrentBatch | None, *, operator: bool = True) -> views.TaskPrimaryView:
    return views.primary_for(views.card_for(r, b, NOW), r, b, is_operator=operator)


def test_primary_rule_1_bound_batch_returns_to_capture_even_when_paused() -> None:
    p = primary(row(status="paused"), batch(task_id="tk_1", state="open"))
    assert (p.label, p.action, p.enabled) == ("回到采集", "goto_capture", True)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"platform_done": 60}, "该任务已采满 60 段."),
        ({"status": "completed"}, "该任务已在任务平台标为完成, 不需要再采集."),
        ({"status": "cancelled"}, "该任务已在任务平台取消, 不能再采集. 如有疑问请联系分配人."),
        ({"status": "paused"}, "该任务已在任务平台暂停, 恢复后才能采集."),
    ],
)
def test_primary_rules_2_to_4_keep_the_action_label(fields: dict[str, Any], reason: str) -> None:
    # The button never turns into a state word; the status tag carries the state (tasks.md §2.4).
    p = primary(row(**fields), batch())
    assert (p.label, p.action, p.enabled, p.reason, p.secondary) == ("去采集", "select", False, reason, None)


def test_primary_rule_5_other_batch_running() -> None:
    p = primary(row(), batch(task_id="other", state="open", code="fold_towel"))
    assert not p.enabled and p.reason == "当前批次 20261214-下午 正在采集 fold_towel. 结束该批次后才能换任务."
    assert p.secondary is not None and p.secondary.label == "回到采集"
    trial = primary(row(), batch(state="ending", trial=True))
    assert trial.reason is not None and "体验一段" in trial.reason


def test_primary_rule_6_read_only_and_rule_7_draft() -> None:
    ro = primary(row(), batch(), operator=False)
    assert not ro.enabled and ro.secondary is not None and ro.secondary.label == "查看采集页"
    ok = primary(row(), batch(task_id="other"))
    assert (ok.label, ok.action, ok.enabled) == ("去采集", "select", True)


# -- §5.3 sync text ----------------------------------------------------------------------------


def test_sync_view_states() -> None:
    last = (NOW - timedelta(minutes=10)).isoformat()
    ok = views.sync_view({"state": "ok", "last_success_at": last}, "signed_in", NOW, stale_after_s=86400)
    assert (ok.state, ok.text, ok.tone) == ("ok", "已同步 15:20", "ok")
    off = views.sync_view({"state": "offline", "last_success_at": last}, "signed_in", NOW, stale_after_s=86400)
    assert (off.state, off.text, off.tone) == ("offline", "离线 · 使用 15:20 的缓存", "warn")
    err = views.sync_view({"state": "error", "last_success_at": last}, "signed_in", NOW, stale_after_s=86400)
    assert err.text == "同步失败 · 使用 15:20 的缓存"
    old = (NOW - timedelta(hours=26)).isoformat()
    stale = views.sync_view({"state": "offline", "last_success_at": old}, "signed_in", NOW, stale_after_s=86400)
    assert (stale.state, stale.text, stale.tone) == ("stale", "任务信息已 26 小时未更新", "err")
    assert "12-13 13:30" in stale.title
    out = views.sync_view({"state": "ok"}, "signed_out", NOW, stale_after_s=86400)
    assert (out.state, out.text) == ("signed_out", "未登录")


def test_backoff_sequence_repeats_last_step() -> None:
    seq = (30.0, 60.0, 120.0, 300.0, 900.0)
    assert [views.backoff_s(n, seq) for n in range(1, 8)] == [30, 60, 120, 300, 900, 900, 900]


def test_requirements_lead_with_code_and_end_with_assignment() -> None:
    d = views.detail_for(row(), [], None, NOW, is_operator=True, sync=views.SyncView(state="ok", text="", tone="ok", title=""))
    assert [r.key for r in d.requirements] == [
        "code", "device", "hands", "max_sec", "scene", "due", "priority", "assigned_by", "assigned_at",
    ]
    by_key = {r.key: r.value for r in d.requirements}
    assert (by_key["code"], by_key["assigned_by"], by_key["assigned_at"]) == ("pick_cup", "王组长", d.assigned_at)
