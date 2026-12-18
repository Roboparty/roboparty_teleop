"""Report outbox (tasks.md §6): enqueue rules, state machine, backoff, rejection, restart."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from rp_app.platform import PlatformUnavailable
from support.tasks import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    harness.service.initial_sync_done = True
    try:
        yield harness
    finally:
        harness.close()


async def test_trial_unbound_and_local_batches_produce_no_report(h: Harness) -> None:
    await h.sync()
    assert h.service.prepare_batch_report({"id": "b", "trial": True, "task_id": h.local_id("t_pick_cup")}) is None
    assert h.service.prepare_batch_report({"id": "b", "trial": False, "task_id": None}) is None
    h.store.upsert_task("legacy", "legacy_code", 10)
    assert h.service.prepare_batch_report({"id": "b", "trial": False, "task_id": "legacy", "segments": []}) is None


async def test_report_is_frozen_at_close_and_acked_with_mirror(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 4)
    assert rep["payload"]["task_id"] == "t_pick_cup" and rep["payload"]["station_id"] == "station-test"
    assert rep["payload"]["valid_count"] == 4 and len(rep["payload"]["segments"]) == 4
    # Later supplementary acceptance does not change the queued report.
    h.store.save_segment({"session_id": "late", "batch_id": "b1", "seq": 9, "status": "accepted", "origin": "page"})
    assert h.card("t_pick_cup").progress.pending == 4
    counts = h.service.summary_view(mode="ready", operator_holder=None).counts
    assert (counts.pending_reports, counts.report_tasks) == (1, 1)
    assert await h.service.outbox.process_due() == 1
    row = h.store.get_report(rep["report_id"])
    assert row["state"] == "acked"
    p = h.card("t_pick_cup").progress
    assert (p.platform, p.pending) == (28, 0)
    assert h.fixture.task("t_pick_cup")["platform_done"] == 28


async def test_network_failure_backs_off_and_sync_expedites_retry(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 3)
    h.platform.offline = True
    await h.service.outbox.process_due()
    row = h.store.get_report(rep["report_id"])
    assert (row["state"], row["attempts"]) == ("failed", 1)
    assert h.card("t_pick_cup").progress.pending == 3  # still counted while retrying
    assert [f for f in h.card("t_pick_cup").flags if f.id == "report"][0].tone == "warn"
    assert await h.service.outbox.process_due() == 0  # not due yet
    h.platform.offline = False
    await h.sync()  # success expedites failed reports and reconciles first
    await h.service.outbox.process_due()
    assert h.store.get_report(rep["report_id"])["state"] == "acked"


async def test_backoff_timestamps_follow_sequence(tmp_path: Path) -> None:
    clock = [datetime(2026, 12, 14, 9, 0).astimezone()]
    h = Harness(tmp_path, now=lambda: clock[0])
    h.service.initial_sync_done = True
    try:
        await h.sync()
        rep = h.close_batch("t_pick_cup", 1)
        h.platform.offline = True
        gaps = []
        for _ in range(6):
            await h.service.outbox.send(rep["report_id"])
            row = h.store.get_report(rep["report_id"])
            nxt = datetime.fromisoformat(row["next_attempt_at"])
            gaps.append(round((nxt - clock[0]).total_seconds()))
            clock[0] = nxt + timedelta(seconds=1)
        assert gaps == [30, 60, 120, 300, 900, 900]
    finally:
        h.close()


async def test_rejection_is_terminal_until_operator_retries_with_same_id(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 4)
    h.fixture.edit("t_pick_cup", code="pick_cup_v2")  # platform now refuses the old code
    await h.service.outbox.process_due()
    row = h.store.get_report(rep["report_id"])
    assert (row["state"], row["reject_code"]) == ("rejected", "CODE_MISMATCH")
    p = h.card("t_pick_cup").progress
    assert (p.pending, p.rejected) == (0, 4)
    assert await h.service.outbox.process_due() == 0  # never retried automatically
    detail = h.service.detail_view(h.local_id("t_pick_cup"), is_operator=True)
    assert detail is not None
    rec = next(b for b in detail.batches if b.batch_id == "b1")
    assert rec.report.label == "平台拒收" and rec.retry_enabled

    h.fixture.edit("t_pick_cup", code="pick_cup")  # platform fixed
    retry = await h.service.retry_report(rep["report_id"], command_id="c1")
    assert retry.state == "pending"
    assert await h.service.retry_report(rep["report_id"], command_id="c1") == retry  # idempotent
    await h.service.outbox.process_due()
    row = h.store.get_report(rep["report_id"])
    assert row["state"] == "acked" and row["report_id"] == rep["report_id"]
    from rp_app.workflow.models import WorkflowError

    with pytest.raises(WorkflowError) as exc:
        await h.service.retry_report(rep["report_id"])
    assert exc.value.detail.code == "REPORT_NOT_RETRYABLE"


async def test_restart_resends_sending_reports_once(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 2)
    await h.platform.report_batch(rep["payload"], [rep["report_id"]])  # reached platform, then crash
    h.store.update_report(rep["report_id"], state="sending")
    h.store.reset_sending_reports()
    assert h.store.get_report(rep["report_id"])["state"] == "pending"
    await h.service.outbox.process_due()
    assert h.store.get_report(rep["report_id"])["state"] == "acked"
    assert h.fixture.task("t_pick_cup")["platform_done"] == 26  # 24 + 2, counted once


async def test_stale_ack_does_not_acknowledge_alone(h: Harness) -> None:
    await h.sync()
    rep = h.close_batch("t_pick_cup", 2)
    h.fixture.edit("t_pick_cup", target=80)
    h.fixture.edit("t_pick_cup", target=81)
    await h.sync()  # mirror now at the newest revision
    original = h.platform.report_batch

    async def stale_ack(report, ids):  # type: ignore[no-untyped-def]
        ack = await original(report, ids)
        from dataclasses import replace

        old = replace(ack.checkpoint.task, revision=1)
        return replace(ack, checkpoint=replace(ack.checkpoint, task=old))

    h.platform.report_batch = stale_ack  # type: ignore[method-assign]
    await h.service.outbox.send(rep["report_id"])
    assert h.store.get_report(rep["report_id"])["state"] == "pending"
    h.platform.report_batch = original  # type: ignore[method-assign]
    await h.service.sync._current  # type: ignore[misc]  # re-query triggered by the stale ack
    assert h.store.get_report(rep["report_id"])["state"] == "acked"
    assert h.card("t_pick_cup").progress.settled == 26


async def test_unavailable_report_does_not_block_other_tasks(h: Harness) -> None:
    await h.sync()
    a = h.close_batch("t_pick_cup", 1, batch_id="ba")
    b = h.close_batch("t_fold_towel", 1, batch_id="bb")
    original = h.platform.report_batch

    async def flaky(report, ids):  # type: ignore[no-untyped-def]
        if report["task_id"] == "t_pick_cup":
            raise PlatformUnavailable("timeout")
        return await original(report, ids)

    h.platform.report_batch = flaky  # type: ignore[method-assign]
    await h.service.outbox.process_due()
    assert h.store.get_report(a["report_id"])["state"] == "failed"
    assert h.store.get_report(b["report_id"])["state"] == "acked"


async def test_disabled_platform_never_attempts_or_mutates_queued_reports(h: Harness) -> None:
    await h.sync()
    report = h.close_batch("t_pick_cup", 2)

    class Disabled:
        kind = "disabled"

        async def report_batch(self, *_args, **_kwargs):
            raise AssertionError("disabled task platform must never be called")

    h.service.platform = Disabled()
    assert await h.service.outbox.process_due() == 0
    await h.service.outbox.send(report["report_id"])
    assert h.store.get_report(report["report_id"])["state"] == "pending"
