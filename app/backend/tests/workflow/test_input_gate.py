"""Input-device readiness and the hardware-control gate around batches and review."""

from __future__ import annotations

import asyncio

from rp_app.gateway import AppRuntime
from rp_app.robotlink import RecordingStatusFact
from support.runtime import check, task_id
from support.waiting import eventually

STALE = {"health": "waiting/stale", "reason": "publication permitted", "arm": "requires-A"}
LIVE = {"health": "live", "reason": "publication permitted", "arm": "requires-A"}


def _lane(runtime: AppRuntime, channel: str, lane: dict[str, str]) -> None:
    runtime.teleop.facts.lanes[channel] = dict(lane)
    runtime.workflow.on_teleop_event("teleop_state", {"channel": channel, "health": lane["health"], "reason": lane["reason"]})


def _pico(runtime: AppRuntime, seq: int, action: str, **fields: object) -> None:
    runtime.workflow.on_teleop_event("teleop_control", {"source": "pico", "seq": seq, "action": action, "ok": True, **fields})


async def test_pico_stationary_controllers_stay_ready_without_false_incomplete(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    teleop_state = rt.workflow.state.teleop
    await rt.workflow.execute_command("select_device", {"device": "pico"})
    rt.teleop.facts.legacy_controller_freshness = True

    # Stationary PICO controllers in stand mode while body stays live must NOT show incomplete or input fault.
    for side in ("left", "right"):
        _lane(rt, side, STALE)
    snap = rt.hub.snapshot().capture
    device = check(snap, "device")
    assert device.pass_ is True
    assert device.device_select is not None and device.device_select.ok is True
    assert "静止待机" in device.summary
    assert teleop_state.input_fault_channel is None
    assert snap.statusbar.input.text == "已连接"

    # A real body outage must immediately fail device readiness and mark body fault.
    _lane(rt, "body", STALE)
    device = check(rt.hub.snapshot().capture, "device")
    assert device.pass_ is False
    assert device.device_select is not None and device.device_select.ok is False
    assert teleop_state.input_fault_channel == "body"

    # Once body recovers, stationary controllers return to idle and fault clears.
    _lane(rt, "body", LIVE)
    assert check(rt.hub.snapshot().capture, "device").pass_ is True
    assert teleop_state.input_fault_channel is None


async def test_hardware_controls_stay_locked_until_ready_and_batch_open(started_runtime: AppRuntime) -> None:
    rt = started_runtime
    engine = rt.workflow
    teleop_state = engine.state.teleop

    def mode() -> str:
        return rt.hub.snapshot().capture.mode

    await engine.execute_command("task_select", {"taskId": task_id(rt, "fold_towel")})
    await engine.execute_command("select_robot_mode", {"mode": "board"})
    await engine.execute_command("set_check", {"field": "robotReady", "value": True})
    await engine.execute_command("select_device", {"device": "pico"})

    # Checklist not yet complete (calib & preview unchecked) -> hardware controls locked.
    await asyncio.sleep(0)
    assert rt.teleop.facts.hardware_controls_unlocked is False
    assert mode() == "not_ready"

    # Stray PICO A or X before readiness must NOT kick the UI into capturing.
    rt.teleop.facts.mode = "follow"
    _pico(rt, 1, "A", mode_before="stand", mode="follow", publish=True)
    await eventually(lambda: rt.teleop.facts.mode == "stand")
    assert teleop_state.phase == "standby"
    assert mode() == "not_ready"

    _pico(rt, 2, "X", mode_before="stand", mode="stand", publish=True)
    assert teleop_state.phase == "standby"
    assert mode() == "not_ready"

    # Complete checklist, still draft -> hardware controls STILL locked until batch_start.
    await engine.execute_command("set_check", {"field": "calibrated", "value": True})
    await engine.execute_command("set_check", {"field": "previewOk", "value": True})
    await asyncio.sleep(0)
    assert mode() == "ready"
    assert rt.teleop.facts.hardware_controls_unlocked is False

    # Start batch -> hardware controls unlock!
    await engine.execute_command("batch_start", {})
    await asyncio.sleep(0)
    assert rt.teleop.facts.hardware_controls_unlocked is True

    # Now PICO A enters following and transitions page to capturing.
    rt.teleop.facts.mode = "follow"
    _pico(rt, 3, "A", mode_before="stand", mode="follow", publish=True)
    assert teleop_state.phase == "following"
    assert mode() == "capturing"

    # Recording finishes -> pending review -> hardware controls re-lock!
    _pico(rt, 4, "RECORD_START", request_id="req-hw-1")
    engine.on_robot_status(RecordingStatusFact(
        state="recording", request_id="req-hw-1", session_id="sess-hw-1", probe_available=True,
    ))
    engine.on_robot_status(RecordingStatusFact(
        state="idle", request_id="req-hw-1", session_id="sess-hw-1", result="saved",
        elapsed_seconds=5.0, probe_available=True,
    ))
    await asyncio.sleep(0)
    assert engine.state.recording.review is not None
    assert rt.teleop.facts.hardware_controls_unlocked is False

    # Restore to stand and accept review -> hardware controls unlock again!
    _pico(rt, 5, "X", mode_before="follow", mode="stand", publish=True)
    await eventually(lambda: teleop_state.phase == "standby")
    await engine.execute_command("accept", {"completion": "成功", "tags": []})
    await asyncio.sleep(0)
    assert engine.state.recording.review is None
    assert rt.teleop.facts.hardware_controls_unlocked is True
