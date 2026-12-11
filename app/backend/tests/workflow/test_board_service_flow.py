"""Workflow guards, confirmations and readiness around board-side service start/stop."""

from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient
import pytest

from rp_app.config import AppConfig
from rp_app.contracts import OperatorView
from rp_app.gateway import AppRuntime, create_app
from rp_app.robotlink import BoardServiceOutcome, RecordingStatusFact
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError
from support.api import Api
from support.robot import BoardShell, install_board_shell, publish_status, recording
from support.runtime import check


def test_api_board_services_guards_confirm_and_wizard_step4(api: Api) -> None:
    # Initial mock state: board services running, teleop not started.
    capture = api.capture()
    board = capture["board_services"]
    assert board["state"] == "running"
    assert board["default_ego"] is False
    assert board["can_start"] is False
    assert board["can_stop"] is True
    assert capture["more"]["stop_board_services"]["enabled"] is True

    # Starting teleop (select_device) blocks stop_board_services.
    api.ok("select_device", {"device": "pico"})
    capture = api.capture()
    assert capture["board_services"]["can_stop"] is False
    assert "退出本机遥操" in (capture["board_services"]["stop_reason"] or "")
    assert capture["more"]["stop_board_services"]["enabled"] is False
    assert api.rejected("board_services_stop")["code"] == "TELEOP_RUNNING"

    # Walk through End-Batch Wizard steps 1 -> 2 -> 3 -> 4 (stop board services).
    api.ok("wizard_open")
    api.ok("wizard_set", {"field": "robotSupported", "value": True})
    api.ok("exit_teleop")

    # Now stop_board_services requires 409 confirmation first.
    assert api.confirm("board_services_stop")["data"]["status"] == "succeeded"

    # Wizard step 4 board_closed is auto-checked and board services state is stopped.
    capture = api.capture()
    assert capture["wizard"]["board_closed"] is True
    assert capture["board_services"]["state"] == "stopped"
    assert capture["board_services"]["can_start"] is True
    stopped_link = api.check("link")
    assert stopped_link["pass"] is False
    assert all(a["label"] != "查看诊断" for a in stopped_link.get("actions", []))

    # Close wizard, then start board services with default ego=False from web API.
    api.ok("wizard_close")
    started = api.ok("board_services_start")["data"]
    assert started["status"] == "succeeded"
    assert started["ego"] is False

    capture = api.capture()
    assert capture["board_services"]["state"] == "running"
    assert api.check("link")["pass"] is True
    assert any(
        "start_rp1_teleop.sh --capture" in entry["text"] and "sudo 验证" in entry["text"]
        for entry in capture["log"]
    )


@pytest.mark.parametrize("result", ["failed", "unknown"])
@pytest.mark.parametrize("action", ["start", "stop"])
def test_api_board_service_receipt_preserves_outcome(
    mock_cfg: AppConfig, monkeypatch: pytest.MonkeyPatch, action: str, result: str,
) -> None:
    app = create_app(mock_cfg, fast_mock=True)
    robot = app.state.runtime.robot
    operation = f"board_services_{action}"
    calls = []

    async def fake_action(**_kwargs) -> BoardServiceOutcome:
        calls.append(action)
        return BoardServiceOutcome(action, "板端服务", result, "测试结果", "")

    monkeypatch.setattr(robot, f"{action}_board_services", fake_action)
    if action == "start":
        robot._mock_sessions = dict.fromkeys(mock_cfg.robot.sessions, False)
        original_start = robot.start

        async def start_robot_with_no_capture() -> None:
            await original_start()
            robot._connected = False
            robot.status = RecordingStatusFact()
            robot.on_status(robot.status)

        monkeypatch.setattr(robot, "start", start_robot_with_no_capture)

    with TestClient(app) as client:
        api = Api(client, "cli-board")
        assert api.claim().status_code == 200
        token = api.confirm_prompt(operation)["token"] if action == "stop" else None
        receipt = api.ok(operation, command_id="same-id", confirm_token=token)
        assert receipt["status"] == receipt["data"]["status"] == result
        assert receipt["error"]["code"] == f"BOARD_SERVICES_{result.upper()}"
        if result == "unknown":
            assert "重新检查" in receipt["error"]["next_step"]
        assert api.ok(operation, command_id="same-id", confirm_token=token) == receipt
        assert calls == [action]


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
