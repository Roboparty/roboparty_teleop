"""B6 ↔ B11 task binding (tasks.md §5.2, §6.1, §8): prefill, draft refresh, final checks, close + report."""

from __future__ import annotations

import asyncio

import pytest

from rp_app.contracts import CommandRequest
from rp_app.gateway import AppRuntime
from rp_app.robotlink import DiskUsage
from rp_app.workflow import WorkflowError
from support.runtime import log_texts, task_id
from support.tasks import Fixture
from support.waiting import eventually


def fixture(rt: AppRuntime) -> Fixture:
    return Fixture(rt.config.platform_fixture_path)


async def ready(rt: AppRuntime, device: str = "pnlink") -> None:
    engine = rt.workflow
    await engine.execute_command("select_robot_mode", {"mode": "board"})
    await engine.execute_command("set_check", {"field": "robotReady", "value": True})
    await engine.execute_command("select_device", {"device": device})
    await engine.execute_command("set_check", {"field": "calibrated", "value": True})
    await engine.execute_command("set_check", {"field": "previewOk", "value": True})


def draft(rt: AppRuntime) -> dict:
    return rt.workflow.state.batch.batch


async def test_draft_follows_requirement_changes_and_releases_withdrawn_locks(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    meta = draft(rt)["meta"]
    assert (meta["hands"], meta["max_sec"]) == ("right", 60) and "max_sec" in meta["meta_locked"]
    rt.workflow.state.batch.batch["meta"]["note"] = "人工备注"

    req = dict(fixture(rt).task("t_pick_cup")["requirements"], hands="left", max_sec=None)
    fixture(rt).edit("t_pick_cup", requirements=req, code="pick_cup_v2", target=80)
    await rt.tasks.sync.run_once()

    b = draft(rt)
    assert b["task"] == "pick_cup_v2" and b["target"] == 80 - 24
    assert b["meta"]["hands"] == "left" and b["meta"]["max_sec"] is None
    assert "max_sec" not in b["meta"]["meta_locked"] and b["meta"]["note"] == "人工备注"
    assert any("要求已更新" in t and "pick_cup → pick_cup_v2" in t for t in log_texts(rt))
    precheck = rt.hub.snapshot().capture.precheck
    assert precheck is not None and precheck.meta_locked == ["instruction", "scene", "hands"]


async def test_paused_task_is_unbound_from_draft(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    fixture(rt).edit("t_pick_cup", status="paused")
    await rt.tasks.sync.run_once()
    b = draft(rt)
    assert b["task_id"] is None and b["task"] is None and "meta_locked" not in b["meta"]
    assert log_texts(rt)[0] == "任务 抓取水杯放入托盘 已暂停, 已从草稿批次移除. 请重新选择任务."
    assert rt.hub.snapshot().capture.checks[0].pass_ is False


async def test_started_batch_keeps_snapshot_and_only_logs(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await ready(rt)
    await rt.workflow.execute_command("batch_start", {"target": "5"})
    fixture(rt).edit("t_pick_cup", status="paused", code="pick_cup_v2")
    await rt.tasks.sync.run_once()
    b = draft(rt)
    assert b["state"] == "open" and b["task"] == "pick_cup" and b["task_id"] == task_id(rt, "pick_cup_v2")
    assert any("本批次可以采完" in t for t in log_texts(rt))
    detail = rt.tasks.detail_view(b["task_id"], is_operator=True)
    assert detail is not None and detail.primary.label == "回到采集"
    assert rt.hub.snapshot().tasks.home == "capture"


async def test_device_requirement_is_a_hard_limit(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pour_water")})  # requires PICO
    await ready(rt, "pnlink")
    pre = rt.hub.snapshot().capture.precheck
    assert pre is not None and pre.device_block and "PICO" in pre.device_block
    with pytest.raises(WorkflowError) as exc:
        await rt.workflow.execute_command("batch_start", {})
    assert exc.value.detail.code == "TASK_DEVICE_MISMATCH"
    assert draft(rt)["state"] == "draft"


async def test_locked_fields_ignore_form_values(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await ready(rt)
    await rt.workflow.execute_command(
        "batch_start", {"meta": {"hands": "left", "maxSec": "5", "instruction": "x", "note": "备注"}}
    )
    meta = draft(rt)["meta"]
    assert (meta["hands"], meta["max_sec"], meta["note"]) == ("right", 60, "备注")
    assert meta["task_requirements"]["device"] == "pnlink"


async def test_requirement_change_while_starting_keeps_draft(started_runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    rt = started_runtime
    await rt.workflow.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await ready(rt)
    started, resume = asyncio.Event(), asyncio.Event()
    refresh = rt.robot.refresh_disk

    async def delayed() -> DiskUsage:
        started.set()
        await resume.wait()
        return await refresh()

    monkeypatch.setattr(rt.robot, "refresh_disk", delayed)
    start = asyncio.create_task(rt.commands.run("cli", "start", "batch_start", CommandRequest()))
    await started.wait()
    fixture(rt).edit("t_pick_cup", instruction="新的指令")
    await rt.tasks.sync.run_once()
    resume.set()
    res = await start
    assert res.status_code == 409 and b"TASK_CHANGED" in res.body
    assert draft(rt)["state"] == "draft" and draft(rt)["meta"]["instruction"] == "新的指令"


async def test_close_batch_enqueues_report_atomically_and_it_is_acked(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    engine = rt.workflow
    tid = task_id(rt, "pick_cup")
    await engine.execute_command("task_select", {"taskId": tid})
    await ready(rt)
    await engine.execute_command("batch_start", {"target": "5"})
    b = draft(rt)
    for i in range(1, 3):
        rt.store.save_segment({"session_id": f"s{i}", "batch_id": b["id"], "seq": i, "status": "accepted", "origin": "page"})
    rt.store.save_segment({"session_id": "s3", "batch_id": b["id"], "seq": 3, "status": "redo", "origin": "page"})
    b["segments"] = rt.store.list_batch_segments(b["id"])
    assert rt.tasks.list_view().items  # sanity
    card = next(c for c in rt.tasks.list_view().items if c.id == tid)
    assert (card.progress.current, card.progress.done) == (2, 26)

    await engine.execute_command("wizard_open", {})
    summary = rt.hub.snapshot().capture.wizard.summary  # type: ignore[union-attr]
    assert summary.task_progress is not None
    assert summary.task_progress.text == "任务进度: 本批次 +2 段, 累计 26 / 60 段. 将自动上报任务平台."
    await engine.execute_command("wizard_set", {"field": "robotSupported", "value": True})
    await engine.execute_command("exit_teleop", {})
    assert (await engine.execute_command("wizard_close", {}))["finished"] is True

    report = rt.store.get_batch_report(b["id"])
    assert report is not None and report["valid_count"] == 2 and report["payload"]["code"] == "pick_cup"
    assert rt.store.get_wizard(b["id"]) is None
    await eventually(lambda: rt.store.get_batch_report(b["id"])["state"] == "acked")
    assert fixture(rt).task("t_pick_cup")["platform_done"] == 26
    card = next(c for c in rt.tasks.list_view().items if c.id == tid)
    assert (card.progress.platform, card.progress.pending, card.progress.settled) == (26, 0, 26)
    assert draft(rt)["state"] == "draft" and draft(rt)["id"] != b["id"]


async def test_close_failure_with_full_buffer_keeps_batch_and_wizard(started_runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    rt = started_runtime
    engine = rt.workflow
    await engine.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await ready(rt)
    await engine.execute_command("batch_start", {"target": "5"})
    batch_id = draft(rt)["id"]
    await engine.execute_command("wizard_open", {})
    await engine.execute_command("wizard_set", {"field": "robotSupported", "value": True})
    await engine.execute_command("exit_teleop", {})
    monkeypatch.setattr(rt.store, "close_batch_with_report", lambda batch, report: "rejected")
    with pytest.raises(WorkflowError) as exc:
        await engine.execute_command("wizard_close", {})
    assert exc.value.detail.code == "DB_WRITE_FAILED"
    assert draft(rt)["id"] == batch_id and draft(rt)["state"] == "open"
    assert engine.state.batch.wizard is not None


async def test_buffered_close_starts_a_fresh_draft_and_sends_after_flush(started_runtime: AppRuntime) -> None:
    from support.store import failing_inserts

    rt = started_runtime
    engine = rt.workflow
    await engine.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await ready(rt)
    await engine.execute_command("batch_start", {"target": "5"})
    batch_id = draft(rt)["id"]
    await engine.execute_command("wizard_open", {})
    await engine.execute_command("wizard_set", {"field": "robotSupported", "value": True})
    await engine.execute_command("exit_teleop", {})
    with failing_inserts(rt.store.db_path, "task_reports"):
        await engine.execute_command("wizard_close", {})
        assert rt.store.pending_write_count >= 1
        assert draft(rt)["id"] != batch_id and draft(rt)["state"] == "draft"
        assert rt.store.get_batch_report(batch_id) is None  # never sent from memory
    rt.store.flush_buffered_writes()
    rt.tasks.outbox.wake()
    await eventually(lambda: (rt.store.get_batch_report(batch_id) or {}).get("state") == "acked")
