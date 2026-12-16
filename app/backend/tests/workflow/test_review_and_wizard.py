"""Review entry/restore activity log and end-batch wizard board-service step."""

from __future__ import annotations

import asyncio

from rp_app.gateway import AppRuntime
from rp_app.robotlink import RecordingStatusFact
from support.runtime import log_texts, task_id
from support.waiting import eventually


async def test_open_review_and_restore_log_closure(started_runtime: AppRuntime) -> None:
    """Entering review while following logs trial/restore reminders, and restore completion logs standby closure."""
    rt = started_runtime
    engine = rt.workflow
    await engine.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await engine.execute_command("select_robot_mode", {"mode": "board"})
    await engine.execute_command("set_check", {"field": "robotReady", "value": True})
    await engine.execute_command("select_device", {"device": "pnlink"})
    await engine.execute_command("set_check", {"field": "calibrated", "value": True})
    await engine.execute_command("set_check", {"field": "previewOk", "value": True})
    await engine.execute_command("batch_start", {"target": 5})

    await engine.execute_command("follow", {}, who="操作员 (页面)")
    await eventually(lambda: engine.state.teleop.phase == "following")
    engine.on_teleop_event("teleop_control", {
        "source": "dj06", "seq": 1, "action": "RECORD_START", "ok": True, "request_id": "req-log-1",
    })
    engine.on_robot_status(RecordingStatusFact(
        state="recording", request_id="req-log-1", session_id="sess-log-1", probe_available=True,
    ))
    engine.on_robot_status(RecordingStatusFact(
        state="idle", request_id="req-log-1", session_id="sess-log-1", result="saved",
        elapsed_seconds=6.0, probe_available=True,
    ))
    await asyncio.sleep(0)

    await engine.execute_command("open_review", {})
    logs = log_texts(rt)
    assert any("首段试采" in text for text in logs)
    assert any("机器人仍在跟随" in text and "更多" in text and "X" in text for text in logs)

    await engine.execute_command("restore", {}, who="操作员 (键盘)")
    assert any("复原只让目标回站姿" in text for text in log_texts(rt))

    await eventually(lambda: any(
        (entry.text, entry.level) == ("目标已回站姿", "ok") for entry in rt.hub.snapshot().capture.log
    ))


async def test_wizard_recheck_only_completes_board_step_when_stop_confirmed(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    engine = rt.workflow
    sessions = rt.config.robot.sessions
    await engine.execute_command("wizard_open", {})
    await engine.execute_command("wizard_set", {"field": "robotSupported", "value": True})
    await engine.execute_command("exit_teleop", {})
    batch_id = rt.hub.snapshot().capture.batch.id

    async def recheck() -> str:
        return (await engine.execute_command("board_services_check", {}))["state"]

    rt.robot._mock_sessions = dict.fromkeys(sessions, False)
    rt.robot._mock_ssh_ok = False
    assert await recheck() == "unknown"
    assert rt.store.get_wizard(batch_id)["board_closed"] is False

    rt.robot._mock_ssh_ok = True
    rt.robot._mock_sessions[sessions[0]] = True
    assert await recheck() == "partial"
    assert rt.store.get_wizard(batch_id)["board_closed"] is False

    rt.robot._mock_sessions[sessions[0]] = False
    assert await recheck() == "stopped"
    assert rt.store.get_wizard(batch_id)["board_closed"] is True
    assert rt.hub.snapshot().capture.wizard.board_closed is True
