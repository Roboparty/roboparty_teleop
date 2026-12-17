"""Capture safety regressions shared with the interactive prototype."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import time

import pytest

from rp_app.gateway import AppRuntime
from rp_app.robotlink import RecordingStatusFact
from rp_app.teleop.service import TeleopCommandResult
from rp_app.workflow.models import ActiveSegment, WorkflowError
from support.robot import publish_status, recording
from support.runtime import check, task_id
from support.waiting import eventually


@pytest.fixture
async def ready_runtime(started_runtime: AppRuntime) -> AppRuntime:
    rt = started_runtime
    engine = rt.workflow
    await engine.execute_command("task_select", {"taskId": task_id(rt, "pick_cup")})
    await engine.execute_command("select_robot_mode", {"mode": "board"})
    await engine.execute_command("set_check", {"field": "robotReady", "value": True})
    await engine.execute_command("select_device", {"device": "pnlink"})
    await engine.execute_command("set_check", {"field": "calibrated", "value": True})
    await engine.execute_command("set_check", {"field": "previewOk", "value": True})
    await engine.execute_command("batch_start", {"target": 5})
    await engine.execute_command("follow")
    await eventually(lambda: not engine.state.teleop.in_transition())
    return rt


def owned_recording(rt: AppRuntime, *, elapsed: float = 12.5) -> RecordingStatusFact:
    rt.workflow.on_teleop_event("teleop_control", {
        "source": "dj06", "action": "RECORD_START", "ok": True, "request_id": "owned-request",
    })
    fact = recording(request_id="owned-request", session_id="owned-session", elapsed_seconds=elapsed)
    publish_status(rt, fact)
    assert rt.workflow.state.recording.orphan is None
    return fact


@pytest.mark.parametrize("decision", ["accept", "defer", "redo"])
@pytest.mark.parametrize("phase", ["following", "hold", "restoring"])
async def test_next_segment_requires_restore_after_review(
    ready_runtime: AppRuntime, decision: str, phase: str,
) -> None:
    rt = ready_runtime
    engine = rt.workflow
    fact = owned_recording(rt)
    publish_status(rt, replace(fact, state="idle", result="saved"))
    await engine.execute_command("open_review")
    if phase == "restoring":
        await engine.execute_command("restore")
    else:
        engine.state.teleop.phase = phase
    await engine.execute_command(decision, {"completion": "成功"})

    assert engine.state.recording.review is None
    assert engine.state.teleop.phase == phase
    for command in ("follow", "record_start"):
        with pytest.raises(WorkflowError) as blocked:
            await engine.execute_command(command)
        assert blocked.value.detail.code == "NOT_STANDBY"
    capture = rt.hub.snapshot().capture
    assert check(capture, "publish").pass_ is False
    assert engine.capture.hardware_controls_should_be_unlocked() is False
    assert capture.beats.primary is not None
    if phase == "restoring":
        assert capture.beats.primary.processing
    else:
        assert capture.beats.primary.cmd == "restore"
        await engine.execute_command("restore")
    await eventually(lambda: engine.state.teleop.phase == "standby")
    assert rt.hub.snapshot().capture.beats.primary.cmd == "follow"
    await engine.execute_command("follow")
    await eventually(lambda: not engine.state.teleop.in_transition())
    assert engine.guards.check_hard_guard("record_start") is None


@pytest.mark.parametrize("board_state", ["unknown", "starting", "stale_idle", "unavailable_idle", "fresh_idle"])
async def test_unknown_start_requires_a_fresh_board_result(
    ready_runtime: AppRuntime, board_state: str,
) -> None:
    rt = ready_runtime
    engine = rt.workflow
    rec = engine.state.recording
    rec.seg = ActiveSegment(seq=1, trial=True, request_id="timeout", run_id=rt.teleop.run_id)
    rec.result_unknown = True
    started = rec.seg.started_mono
    for command in ("follow", "record_start"):
        with pytest.raises(WorkflowError) as blocked:
            await engine.execute_command(command)
        assert blocked.value.detail.code == "RESULT_UNKNOWN"
    state = "idle" if board_state.endswith("idle") else board_state
    fact = recording(
        state=state,
        request_id="timeout" if state == "starting" else "",
        received_mono=started - 1 if board_state == "stale_idle" else time.monotonic(),
        probe_available=state != "unknown" and board_state != "unavailable_idle",
    )
    publish_status(rt, fact)
    await engine.execute_command("refresh_status")
    if board_state != "fresh_idle":
        assert rec.result_unknown
        assert rec.seg is not None
        return
    assert not rec.result_unknown
    assert rec.seg is None
    assert engine.guards.check_hard_guard("record_start")[0] == "NOT_STANDBY"
    assert rt.hub.snapshot().capture.beats.primary.cmd == "restore"


@pytest.mark.parametrize("state", ["saving", "unknown"])
async def test_elapsed_fallback_freezes_until_board_recording_resumes(
    ready_runtime: AppRuntime, state: str,
) -> None:
    rt = ready_runtime
    engine = rt.workflow
    fact = owned_recording(rt)
    rec = engine.state.recording
    publish_status(rt, replace(fact, state=state, elapsed_seconds=0))
    before = rt.hub.snapshot().capture.seg
    assert before is not None
    assert before.elapsed_s == 12.5
    assert before.running is False
    rec.seg.started_mono -= 30
    assert rt.hub.snapshot().capture.seg.elapsed_s == before.elapsed_s
    if state == "unknown":
        publish_status(rt, replace(fact, elapsed_seconds=15.0))
        assert rt.hub.snapshot().capture.seg.running is True
        assert rt.hub.snapshot().capture.seg.elapsed_s == 15.0
    publish_status(rt, replace(fact, state="idle", result="saved", elapsed_seconds=15.25))
    assert rec.review.duration_s == 15.25
    assert rt.store.list_batch_segments(engine.state.batch.batch["id"])[0]["duration_s"] == 15.25


@pytest.mark.parametrize("first,second", [("stop_save", "wrap_up"), ("wrap_up", "stop_save")])
async def test_stop_and_wrap_up_issue_only_one_stop(
    ready_runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch, first: str, second: str,
) -> None:
    rt = ready_runtime
    engine = rt.workflow
    owned_recording(rt)
    entered, release = asyncio.Event(), asyncio.Event()
    original = rt.teleop.send_command
    stops = 0

    async def send(command: str) -> TeleopCommandResult:
        nonlocal stops
        if command == "record_stop":
            stops += 1
            entered.set()
            await release.wait()
        return await original(command)

    monkeypatch.setattr(rt.teleop, "send_command", send)
    task = asyncio.create_task(engine.execute_command(first))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(WorkflowError) as blocked:
            await engine.execute_command(second)
        assert blocked.value.detail.code == "BUSY"
    finally:
        release.set()
        await task
    assert stops == 1


@pytest.mark.parametrize("unknown", [False, True])
async def test_late_hardware_follow_cannot_skip_required_restore_or_unknown_result(
    ready_runtime: AppRuntime, unknown: bool,
) -> None:
    rt = ready_runtime
    engine = rt.workflow
    if unknown:
        engine.state.recording.seg = ActiveSegment(
            seq=1, trial=True, request_id="timeout", run_id=rt.teleop.run_id,
        )
        engine.state.recording.result_unknown = True
    else:
        fact = owned_recording(rt)
        publish_status(rt, replace(fact, state="idle", result="saved"))
        await engine.execute_command("open_review")
        await engine.execute_command("defer")
    engine.state.teleop.phase = "hold"
    engine.on_teleop_event("teleop_control", {
        "source": "dj06", "action": "A", "ok": True, "mode": "follow",
    })
    assert engine.state.teleop.phase != "following"
    assert not engine.capture.hardware_controls_should_be_unlocked()


async def test_late_hardware_start_is_not_adopted_before_restore(ready_runtime: AppRuntime) -> None:
    rt = ready_runtime
    engine = rt.workflow
    fact = owned_recording(rt)
    publish_status(rt, replace(fact, state="idle", result="saved"))
    await engine.execute_command("open_review")
    await engine.execute_command("defer")
    engine.on_teleop_event("teleop_control", {
        "source": "dj06", "action": "RECORD_START", "ok": True, "request_id": "late-request",
    })
    assert engine.state.recording.seg is None
    publish_status(rt, recording(request_id="late-request", session_id="late-session"))
    assert engine.state.recording.orphan.session_id == "late-session"
    assert len(engine.state.batch.batch["segments"]) == 1


async def test_disconnect_after_saving_preserves_latest_board_duration(ready_runtime: AppRuntime) -> None:
    rt = ready_runtime
    fact = owned_recording(rt)
    publish_status(rt, replace(fact, state="saving", elapsed_seconds=19.0))
    publish_status(rt, replace(fact, state="unknown", elapsed_seconds=0))
    assert rt.hub.snapshot().capture.seg.elapsed_s == 19.0
