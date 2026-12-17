"""Mirror sync & checkpoint merge (tasks.md §2.2, §5): versions, lost acks, withdrawals, failures."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from rp_app.platform import PlatformTask, TaskCheckpoint
from rp_app.tasks.sync import StaleCheckpoint, plan_merge
from support.tasks import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


async def test_first_sync_mirrors_assignments_with_local_uuid_ids(h: Harness) -> None:
    await h.sync()
    assert h.service.sync.state["state"] == "ok"
    view = h.service.list_view()
    assert len(view.items) == 8 and view.account.account and view.account.account.display_name == "张晓"
    pick = h.card("t_pick_cup")
    assert pick.id != "t_pick_cup" and pick.id.startswith("tk_") and pick.source == "platform"
    assert pick.progress.platform == 24 and pick.flags[0].id == "high"
    # Tabs: completed → done, cancelled → only in "all".
    assert view.counts.todo == 6 and view.counts.done == 1 and view.counts.all == 8
    # Summary filter counts equal the number of cards each filter shows (tasks.md §5.1).
    summary = h.service.summary_view(mode="ready", operator_holder=None).counts
    for flag, count in (("due_soon", summary.due_soon), ("overdue", summary.overdue), ("report", summary.report_tasks)):
        assert count == sum(1 for c in view.items if any(f.id == flag for f in c.flags)), flag


async def test_resync_same_revision_is_a_no_op_and_content_change_needs_new_revision(h: Harness) -> None:
    await h.sync()
    lid = h.local_id("t_pick_cup")
    await h.sync()
    assert h.local_id("t_pick_cup") == lid
    h.fixture.edit("t_pick_cup", bump=False, target=99)  # same revision, different content
    await h.sync()
    assert h.service.sync.state["state"] == "error"
    assert h.card("t_pick_cup").target == 60  # cache kept
    h.fixture.edit("t_pick_cup", target=99)
    await h.sync()
    assert h.service.sync.state["state"] == "ok" and h.card("t_pick_cup").target == 99


async def test_lost_ack_is_reconciled_by_sync_without_double_counting(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 4)
    assert h.card("t_pick_cup").progress.settled == 28  # 24 + 4 pending
    # The platform accepted it, but the response never arrived.
    await h.platform.report_batch(rep["payload"], [rep["report_id"]])
    assert h.card("t_pick_cup").progress.settled == 28
    await h.sync()
    p = h.card("t_pick_cup").progress
    assert (p.platform, p.pending, p.settled) == (28, 0, 28)
    assert h.store.get_report(rep["report_id"])["state"] == "acked"
    await h.sync()
    assert h.card("t_pick_cup").progress.settled == 28


async def test_older_checkpoint_is_dropped_whole(h: Harness) -> None:
    await h.sync()
    account = h.service.session.account_id or ""
    existing = h.store.platform_task_rows(account)
    raw = {k: v for k, v in h.fixture.task("t_pick_cup").items() if k != "assigned"}
    old = TaskCheckpoint(task=PlatformTask.from_dict({**raw, "revision": 0}), checked_report_ids=(), accepted_report_ids=())
    with pytest.raises(StaleCheckpoint):
        plan_merge(existing=existing, items=[old], requested={})


def test_checkpoint_scope_must_echo_the_query() -> None:
    raw = {"task_id": "t1", "revision": 1, "code": "c", "title": "c", "status": "active", "target": 5, "platform_done": 0}
    task = PlatformTask.from_dict(raw)
    from rp_app.platform import PlatformProtocolError

    with pytest.raises(PlatformProtocolError, match="范围"):
        plan_merge(existing={}, items=[TaskCheckpoint(task=task, checked_report_ids=("r1",))], requested={"t1": ["r1", "r2"]})
    with pytest.raises(PlatformProtocolError, match="不属于"):
        plan_merge(
            existing={},
            items=[TaskCheckpoint(task=task, checked_report_ids=("r1",), accepted_report_ids=("r1", "rX"))],
            requested={"t1": ["r1"]},
        )
    with pytest.raises(PlatformProtocolError, match="缺少"):
        plan_merge(existing={}, items=[TaskCheckpoint(task=task)], requested={"t9": ["r1"]})


async def test_withdrawn_task_kept_when_it_has_batches_and_deleted_otherwise(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 2)
    await h.platform.report_batch(rep["payload"], [rep["report_id"]])  # accepted, response lost
    pick, drawer = h.local_id("t_pick_cup"), h.local_id("t_open_drawer")
    h.fixture.edit("t_pick_cup", assigned=False)
    h.fixture.edit("t_open_drawer", assigned=False)
    await h.sync()
    ids = {c.id: c for c in h.service.list_view().items}
    assert drawer not in ids
    assert ids[pick].status.id == "cancelled" and ids[pick].tab == "none"
    # The pending report is still reconciled although the task is no longer assigned.
    assert h.store.get_report(rep["report_id"])["state"] == "acked"
    assert ids[pick].progress.platform == 26 and ids[pick].progress.pending == 0


async def test_offline_and_protocol_errors_keep_cache(h: Harness) -> None:
    await h.sync()
    h.platform.offline = True
    await h.sync()
    assert h.service.sync.state["state"] == "offline"
    assert h.service.sync_view().text.startswith("离线 · 使用 ")
    assert len(h.service.list_view().items) == 8
    h.platform.offline = False
    h.fixture.path.write_text("{broken", encoding="utf-8")
    await h.sync()
    assert h.service.sync.state["state"] == "error" and len(h.service.list_view().items) == 8


async def test_stale_after_24h(tmp_path: Path) -> None:
    clock = [datetime(2026, 12, 14, 9, 0).astimezone()]
    h = Harness(tmp_path, now=lambda: clock[0])
    try:
        await h.sync()
        h.platform.offline = True
        clock[0] += timedelta(hours=26)
        await h.sync()
        view = h.service.sync_view()
        assert (view.state, view.text) == ("stale", "任务信息已 26 小时未更新")
        assert h.service.detail_view(h.local_id("t_pick_cup"), is_operator=True).stale  # type: ignore[union-attr]
    finally:
        h.close()


async def test_manual_requests_are_coalesced(h: Harness) -> None:
    await h.sync()
    calls = 0
    original = h.platform.list_assignments

    async def counting(cursor, pending):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return await original(cursor, pending)

    h.platform.list_assignments = counting  # type: ignore[method-assign]
    h.service.sync.request()  # within min-gap of the previous sync → ignored
    h.service.sync._last_started = None
    h.service.sync.request()
    h.service.sync.request()  # already running → merged
    await h.service.sync._current  # type: ignore[misc]
    assert calls == 1


async def test_platform_tasks_never_merge_into_same_id_local_task(h: Harness) -> None:
    h.store.upsert_task("t_pick_cup", "pick_cup", 60, base_done=24)
    await h.sync()
    cards = [c for c in h.service.list_view().items if c.code == "pick_cup"]
    assert sorted(c.source for c in cards) == ["local", "platform"]
    local = next(c for c in cards if c.source == "local")
    assert local.id == "t_pick_cup" and local.progress.settled == 24
    assert [f.id for f in local.flags] == ["local"]


async def test_completion_time_survives_sync_and_keeps_newest_task_first(h: Harness) -> None:
    await h.sync()
    previous = datetime.fromisoformat(h.fixture.task("t_stack_blocks")["completed_at"])
    pick_completed = (previous + timedelta(days=1)).isoformat()
    fold_completed = (previous + timedelta(days=2)).isoformat()
    h.fixture.edit("t_pick_cup", status="completed", completed_at=pick_completed)
    await h.sync()
    pick_id = h.local_id("t_pick_cup")
    fold_id = h.local_id("t_fold_towel")
    stack_id = h.local_id("t_stack_blocks")
    assert h.service.list_view().order.done == [pick_id, stack_id]

    h.fixture.edit("t_fold_towel", status="completed", completed_at=fold_completed)
    await h.sync()
    assert h.service.list_view().order.done == [fold_id, pick_id, stack_id]
    # Later definition changes and repeated sync must not replace the platform's completion time.
    h.fixture.edit("t_pick_cup", note="完成后补充备注")
    await h.sync()
    await h.sync()
    assert h.service.list_view().order.done == [fold_id, pick_id, stack_id]
    assert h.store.task_progress_row(pick_id)["completed_at"] == pick_completed
