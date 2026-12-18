"""Task settlement transactions against the production AppStore and SQLite schema."""

from __future__ import annotations

from rp_app.platform.dto import PlatformTask
from rp_app.store.database import AppStore
from rp_app.store.tasks import TaskUpsert
from support.store import batch_row, failing_inserts, segment_row


def test_close_report_failure_rolls_back_batch_and_wizard_then_replays(store: AppStore) -> None:
    task = PlatformTask.from_dict({
        "task_id": "platform-task", "revision": 1, "code": "pick_cup", "title": "Pick cup",
        "status": "active", "target": 10, "platform_done": 0,
    })
    assert store.apply_task_merge(
        "operator", upserts=[TaskUpsert(local_id="local-task", new=True, task=task, assigned=True)],
    ) == "committed"
    batch = batch_row(task_id="local-task", task="pick_cup", trial=False, state="ending")
    store.save_batch(batch)
    store.save_segment(segment_row("s1", trial=False, status="accepted"))
    wizard = {"robot_supported": True, "exited": True, "board_closed": False}
    store.save_wizard(batch["id"], wizard)
    closed = {**batch, "state": "closed", "ended_at": "2026-12-08T06:00:00Z"}
    payload = {"task_id": "platform-task", "code": "pick_cup", "valid_count": 1}
    report = {
        "report_id": "report-1", "task_id": "local-task", "account_id": "operator",
        "valid_count": 1, "payload": payload,
    }

    # Fail the last statement after the batch upsert and wizard deletion have executed.
    with failing_inserts(store.db_path, "task_reports") as admin:
        assert store.close_batch_with_report(closed, report) == "buffered"
        assert store.pending_write_count == 1
        assert admin.execute("SELECT state, ended_at FROM batches WHERE id = 'b1'").fetchone() == ("ending", None)
        assert store.get_wizard(batch["id"]) == wizard
        assert admin.execute("SELECT COUNT(*) FROM wizard_state WHERE batch_id = 'b1'").fetchone()[0] == 1
        assert admin.execute("SELECT COUNT(*) FROM task_reports").fetchone()[0] == 0

    assert store.flush_buffered_writes() == 1
    assert store.pending_write_count == 0
    assert store.get_wizard(batch["id"]) is None
    saved = store.get_batch_report(batch["id"])
    assert saved is not None
    assert (saved["report_id"], saved["state"], saved["valid_count"], saved["payload"]) == (
        "report-1", "pending", 1, payload,
    )
    progress = store.task_progress_row("local-task")
    assert progress is not None and progress["pending"] == 1
    assert [(row["id"], row["ended_at"]) for row in store.task_batch_rows("local-task")] == [
        (batch["id"], closed["ended_at"]),
    ]
