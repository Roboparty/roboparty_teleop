"""Recording ownership, start timeouts, wrap-up, restart recovery, and probe-error reporting."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from rp_app.config import load_config
from rp_app.contracts import CommandRequest
from rp_app.gateway import AppRuntime, create_app
from rp_app.robotlink import DiskUsage, RecordingStatusFact
from rp_app.teleop.service import TeleopCommandResult
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError
from rp_app.workflow.queries import wizard_step1
from support.api import Api
from support.robot import foreign_recording, publish_status, recording
from support.runtime import check, task_id


def _owned_record_start(engine, request_id: str = "owned", source: str = "gamepad") -> None:
    engine.on_teleop_event("teleop_control", {
        "source": source, "action": "RECORD_START", "ok": True, "request_id": request_id,
    })


def test_restart_restores_pending_review_and_ignores_saved_replay(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    first = AppRuntime(cfg)
    batch = first.store.get_active_batch()
    assert batch is not None
    for seq, status in enumerate(("accepted", "pending_accept"), start=1):
        first.store.save_segment({"session_id": status, "batch_id": batch["id"], "seq": seq, "status": status})
    first.store.set_setting("active_segment", {"batch_id": batch["id"], "segment": {
        "seq": 2, "trial": False, "request_id": "req-interrupted", "session_id": "pending_accept",
        "marks": [{"tag": "抖动", "elapsed_s": 1.2}],
    }})
    first.store.close()

    with TestClient(create_app(cfg, fast_mock=True)) as client:
        api = Api(client)
        assert api.login().status_code == 200
        rt = api.runtime
        for session_id in ("accepted", "pending_accept", "accepted"):
            rt.workflow.on_robot_status(RecordingStatusFact(
                state="idle", result="saved", session_id=session_id, probe_available=True,
            ))
        assert api.ok("open_review")["data"]["session_id"] == "pending_accept"
        assert api.capture()["review"]["marks"][0]["tag"] == "抖动"
        assert rt.store.get_setting("active_segment") is None
        assert [segment["status"] for segment in rt.store.list_batch_segments(batch["id"])] == [
            "accepted", "pending_accept",
        ]


async def test_restart_reconciles_owned_save_and_keeps_live_marks(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    first = AppRuntime(cfg, fast_mock=True)
    engine = first.workflow
    engine.state.batch.batch["state"] = "open"
    first.store.save_batch(engine.state.batch.batch)
    first.teleop.status = "running"
    first.teleop.run_id = "previous-run"
    engine.on_robot_status(RecordingStatusFact(state="idle", session_id="external", result="saved"))
    _owned_record_start(engine)
    board = recording(request_id="owned", session_id="owned-session")
    engine.on_robot_status(board)
    await engine.execute_command("mark", {"tag": "抖动"})
    # Simulate an abrupt process exit: no orderly runtime shutdown, only the DB handle is released.
    engine.shutdown_timers()
    first.store.close()

    second = AppRuntime(cfg, fast_mock=True)
    recovered = second.workflow
    rec = recovered.state.recording
    try:
        publish_status(second, board)
        assert rec.orphan is not None and rec.orphan.session_id == "owned-session"
        assert not rec.is_recording_like(teleop_status=second.teleop.status, teleop_run_id=second.teleop.run_id)
        recovered.on_robot_status(replace(board, state="idle", result="saved"))
        await asyncio.sleep(0)
        review = rec.review
        assert review is not None and review.session_id == "owned-session"
        assert review.seq == 1 and review.trial and review.marks[0]["tag"] == "抖动"
        assert second.store.list_segment_marks("owned-session")[0]["tag"] == "抖动"
        assert second.store.get_setting("active_segment") is None
    finally:
        await second.stop()


@pytest.mark.parametrize("waiting_state", ["idle", "starting"])
async def test_start_timeout_and_recording_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, waiting_state: str,
) -> None:
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), record_start_timeout_s=0.02)
    rt = AppRuntime(cfg)
    engine = rt.workflow
    rec = engine.state.recording
    rt.teleop.status = "running"
    rt.teleop.run_id = "test-run"
    fact = RecordingStatusFact(
        state=waiting_state, request_id="local" if waiting_state == "starting" else "", probe_available=True,
    )

    async def send_command(command: str) -> TeleopCommandResult:
        assert command == "record_start"
        engine.on_robot_status(fact)
        _owned_record_start(engine, "local", source="keyboard")
        return TeleopCommandResult(ok=True, status="confirmed")

    monkeypatch.setattr(rt.teleop, "send_command", send_command)
    try:
        assert (await engine.capture.cmd_record_start({}, "test"))["request_id"] == "local"
        with pytest.raises(WorkflowError) as blocked:
            await engine.execute_command("record_start")
        assert blocked.value.detail.code == "BUSY"
        assert rec.start_timeout_timer is not None
        await rec.start_timeout_timer
        assert rec.result_unknown
        engine.on_robot_status(replace(fact, state="idle", request_id="foreign", session_id="foreign", result="saved"))
        assert rec.review is None
        assert rt.store.list_batch_segments(engine.state.batch.batch["id"])[0]["origin"] == "external"
        engine.on_robot_status(replace(fact, state="recording", request_id="local", session_id="owned"))
        assert not rec.result_unknown
        assert rec.seg is not None and rec.seg.session_id == "owned"
        with pytest.raises(WorkflowError) as forbidden:
            await engine.execute_command("robot_control", {"action": "reset"})
        assert forbidden.value.detail.code == "RECORDING_ACTIVE"
        rt.robot.status = recording(state="idle", request_id="foreign")
        await engine.execute_command("refresh_status")
        assert rec.result_unknown
        assert rec.seg is not None and rec.seg.session_id == "owned"
        # A recorder restart never reports the owned session again: refreshing offers to drop it, and
        # only the confirmed refresh does.
        with pytest.raises(ConfirmRequiredError) as lost:
            await engine.execute_command("refresh_status")
        assert lost.value.prompt.code == "SEGMENT_RESULT_LOST" and "owned" in lost.value.prompt.text
        assert rec.result_unknown and rec.seg is not None
        await engine.execute_command("refresh_status", confirm_token=lost.value.prompt.token)
        assert not rec.result_unknown and rec.seg is None
        assert rt.store.get_setting("active_segment") is None
        assert engine.guards.check_hard_guard("record_start")[0] != "RESULT_UNKNOWN"
    finally:
        engine.shutdown_timers()
        rt.store.close()


@pytest.mark.parametrize("board", ["fresh_idle", "stale_idle", "probe_down", "still_recording"])
async def test_restart_after_board_recorder_restart_recovers_only_on_fresh_idle(tmp_path: Path, board: str) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    first = AppRuntime(cfg, fast_mock=True)
    engine = first.workflow
    engine.state.batch.batch["state"] = "open"
    first.store.save_batch(engine.state.batch.batch)
    first.teleop.status = "running"
    first.teleop.run_id = "previous-run"
    _owned_record_start(engine)
    engine.on_robot_status(recording(request_id="owned", session_id="lost-session"))
    assert engine.state.recording.seg is not None and engine.state.recording.seg.session_id == "lost-session"
    # Abrupt app exit mid-recording: no orderly shutdown, only the DB handle is released.
    engine.shutdown_timers()
    first.store.close()

    second = AppRuntime(cfg, fast_mock=True)
    recovered = second.workflow
    rec = recovered.state.recording
    try:
        assert rec.result_unknown and rec.seg is not None
        fact = {
            "fresh_idle": recording(state="idle"),
            "stale_idle": recording(state="idle", received_mono=rec.seg.started_mono - 1),
            "probe_down": recording(state="idle", probe_available=False),
            "still_recording": recording(request_id="owned", session_id="lost-session"),
        }[board]
        publish_status(second, fact)
        if board == "still_recording":
            assert rec.orphan is not None and rec.orphan.session_id == "lost-session"
        else:
            assert wizard_step1(recovered)[1] == "请先核对板端录制状态和保存结果."
            with pytest.raises(WorkflowError) as blocked:
                await recovered.execute_command("follow")
            assert blocked.value.detail.code == "RESULT_UNKNOWN"
        if board != "fresh_idle":
            await recovered.execute_command("refresh_status")
            assert rec.seg is not None and rec.seg.session_id == "lost-session"
            assert second.store.get_setting("active_segment") is not None
            return

        with pytest.raises(ConfirmRequiredError) as lost:
            await recovered.execute_command("refresh_status")
        await recovered.execute_command("refresh_status", confirm_token=lost.value.prompt.token)
        assert not rec.result_unknown and rec.seg is None and rec.orphan is None
        assert second.store.get_setting("active_segment") is None
        assert wizard_step1(recovered)[0]
        assert recovered.guards.check_hard_guard("record_start")[0] != "RESULT_UNKNOWN"
        assert recovered.guards.check_hard_guard("follow") is None or (
            recovered.guards.check_hard_guard("follow")[0] != "RESULT_UNKNOWN"
        )
        events = second.store._db.fetchall("SELECT kind FROM segment_events WHERE session_id = ?", ("lost-session",))
        assert [e["kind"] for e in events] == ["result_lost"]
        assert any("已放弃本段 lost-session" in entry.text for entry in recovered.state.activity.log)
    finally:
        await second.stop()

    third = AppRuntime(cfg, fast_mock=True)
    try:
        assert third.workflow.state.recording.seg is None
        assert not third.workflow.state.recording.result_unknown
    finally:
        await third.stop()


async def test_wrap_up_reports_stop_failure_and_completes_restore(
    runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = runtime.workflow
    runtime.teleop.status = "running"
    runtime.teleop.run_id = "test-run"
    engine.state.batch.batch["state"] = "open"
    engine.state.teleop.phase = "following"
    _owned_record_start(engine)
    engine.on_robot_status(RecordingStatusFact(
        state="recording", request_id="owned", session_id="capture", probe_available=True,
    ))
    send = runtime.teleop.send_command

    async def send_command(command: str) -> TeleopCommandResult:
        if command == "record_stop":
            return TeleopCommandResult(ok=False, status="failed", code="REJECTED", message="模拟板端拒绝停止")
        return await send(command)

    monkeypatch.setattr(runtime.teleop, "send_command", send_command)
    receipt = await runtime.commands.run("operator", "wrap-id", "wrap_up", CommandRequest())
    assert receipt.status == "failed"
    assert receipt.error.code == "WRAP_UP_FAILED"
    assert receipt.data == {"stop_error": "模拟板端拒绝停止", "restore_error": None}
    assert engine.state.teleop.phase == "restoring"
    assert any("停止并保存失败" in entry.text for entry in engine.state.activity.log)


async def test_batch_start_rechecks_board_after_disk_refresh(
    runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = runtime.workflow
    runtime.teleop.device = "pnlink"
    await runtime.tasks.sync.run_once()
    await engine.execute_command("task_select", {"taskId": task_id(runtime, "pick_cup")})
    refresh_started = asyncio.Event()
    resume = asyncio.Event()
    refresh_disk = runtime.robot.refresh_disk

    async def delayed_refresh() -> DiskUsage:
        refresh_started.set()
        await resume.wait()
        return await refresh_disk()

    monkeypatch.setattr(runtime.robot, "refresh_disk", delayed_refresh)
    first_start = asyncio.create_task(runtime.commands.run("operator", "start-batch", "batch_start", CommandRequest()))
    try:
        await refresh_started.wait()
        second = await runtime.commands.run("operator", "different-id", "batch_start", CommandRequest())
        assert second.status_code == 409 and b"BUSY" in second.body
        publish_status(runtime, foreign_recording("board", "foreign"))
        resume.set()
        response = await first_start
        assert response.status_code == 409 and b"ORPHAN_RECORDING" in response.body
        assert engine.state.batch.batch["state"] == "draft"
        assert runtime.teleop.run_id is None
    finally:
        resume.set()


async def test_recording_probe_error_is_logged_when_board_sessions_are_running(started_runtime: AppRuntime) -> None:
    engine = started_runtime.workflow
    probe_error = "未找到本机 ROS 2 setup: /test/setup.bash"
    fact = RecordingStatusFact(state="unknown", probe_error=probe_error)
    engine.on_robot_status(RecordingStatusFact(state="unknown"))
    engine.on_robot_status(fact)
    engine.on_robot_status(fact)

    capture = started_runtime.hub.snapshot().capture
    link = check(capture, "link")
    assert link.board_services.state == "running"
    assert link.pass_ is False
    warnings = [entry for entry in capture.log if probe_error in entry.text]
    assert len(warnings) == 1
    assert warnings[0].level == "warn"
    assert "重新检查" in warnings[0].text
