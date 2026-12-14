"""Workflow guards, confirmations and readiness around board-side service start/stop."""

from __future__ import annotations

import asyncio
import time

import pytest

from rp_app.contracts import OperatorView
from rp_app.gateway import AppRuntime
from rp_app.robotlink import RecordingStatusFact
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError
from support.robot import BoardShell, install_board_shell, publish_status, recording
from support.runtime import check


async def test_stop_revalidates_recording_and_blocks_concurrent_starts(runtime: AppRuntime) -> None:
    engine = runtime.workflow
    shell = BoardShell(runtime.config.robot.sessions)
    robot = install_board_shell(runtime, shell)

    def publish(state: str, *, age_s: float = 0.0) -> None:
        publish_status(runtime, recording(state=state, received_mono=time.monotonic() - age_s))

    async def stop_rejected(code: str) -> None:
        with pytest.raises(WorkflowError) as rejected:
            await engine.execute_command("board_services_stop")
        assert rejected.value.detail.code == code

    await robot.check_board_services()
    await stop_rejected("RECORD_UNKNOWN")
    publish("idle", age_s=runtime.config.status_timeout_s + 1)
    await stop_rejected("RECORD_UNKNOWN")

    publish("idle")
    runtime.teleop.status = "stopping"
    await stop_rejected("TELEOP_RUNNING")
    runtime.teleop.status = "stopped"

    with pytest.raises(ConfirmRequiredError) as confirm:
        await engine.execute_command("board_services_stop")
    preflight = shell.gate("board-check")
    stop = asyncio.create_task(engine.execute_command(
        "board_services_stop", confirm_token=confirm.value.prompt.token,
    ))
    # Wait until the manager is inside its awaited SSH preflight.
    try:
        await asyncio.wait_for(preflight.entered.wait(), timeout=2)
        for command, args in (
            ("select_device", {"device": "pico"}),
            ("batch_start", {}),
            ("robot_control", {"action": "enable"}),
            ("record_start", {}),
        ):
            with pytest.raises(WorkflowError) as busy:
                await engine.execute_command(command, args)
            assert busy.value.detail.code == "BUSY"
        publish("saving")
    finally:
        preflight.release()
        with pytest.raises(WorkflowError) as recording_active:
            await stop
    assert recording_active.value.detail.code == "RECORDING_ACTIVE"
    assert shell.count("board-stop") == 0
    assert engine.state.device_ops.board_service_busy_action is None


@pytest.mark.parametrize("capture_reappears", [False, True])
async def test_stop_with_unknown_recording_only_cleans_non_capture_leftovers(
    runtime: AppRuntime, capture_reappears: bool,
) -> None:
    engine = runtime.workflow
    shell = BoardShell(["inference_session"])
    robot = install_board_shell(runtime, shell)

    await robot.check_board_services()
    with pytest.raises(ConfirmRequiredError) as confirm:
        await engine.execute_command("board_services_stop")
    token = confirm.value.prompt.token
    if capture_reappears:
        shell.sessions.append("capture_session")
        with pytest.raises(WorkflowError) as unknown:
            await engine.execute_command("board_services_stop", confirm_token=token)
        assert unknown.value.detail.code == "RECORD_UNKNOWN"
        assert shell.count("board-stop") == 0
        assert robot.board_sessions.sessions["capture_session"] is True
    else:
        result = await engine.execute_command("board_services_stop", confirm_token=token)
        assert result["status"] == "succeeded"
        assert shell.count("board-stop") == 1
        assert robot.board_sessions.state == "stopped"


async def test_link_check_stays_pending_while_board_start_is_busy_even_after_idle_arrives(runtime: AppRuntime) -> None:
    engine = runtime.workflow
    shell = BoardShell([], all_sessions=runtime.config.robot.sessions)
    start_gate = shell.gate("board-start")
    robot = install_board_shell(runtime, shell)

    try:
        publish_status(runtime, RecordingStatusFact(state="unknown", received_mono=0.0, probe_available=False))
        await robot.check_board_services()

        start_task = asyncio.create_task(engine.execute_command("board_services_start", {"ego": False}))
        await start_gate.entered.wait()

        # Simulate DDS /recording/status reporting idle before start_rp1_teleop.sh exits.
        publish_status(runtime, recording(state="idle"))

        mid = engine.build_snapshot(1, OperatorView()).capture
        assert mid.board_services is not None
        assert mid.board_services.busy_action == "start"
        assert check(mid, "link").pass_ is False

        # Once start completes, link.pass and button state flip together.
        start_gate.release()
        assert (await start_task)["status"] == "succeeded"

        done = engine.build_snapshot(2, OperatorView()).capture
        assert done.board_services is not None
        assert done.board_services.busy is False
        assert done.board_services.can_start is False
        assert check(done, "link").pass_ is True
    finally:
        start_gate.release()
