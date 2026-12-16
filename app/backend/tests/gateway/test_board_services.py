"""Board-service HTTP guards, confirmation flow, and idempotent outcome receipts."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from rp_app.config import AppConfig
from rp_app.gateway import create_app
from rp_app.robotlink import BoardServiceOutcome, RecordingStatusFact
from support.api import Api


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
        assert api.login().status_code == 200
        assert api.claim().status_code == 200
        token = api.confirm_prompt(operation)["token"] if action == "stop" else None
        receipt = api.ok(operation, command_id="same-id", confirm_token=token)
        assert receipt["status"] == receipt["data"]["status"] == result
        assert receipt["error"]["code"] == f"BOARD_SERVICES_{result.upper()}"
        if result == "unknown":
            assert "重新检查" in receipt["error"]["next_step"]
        assert api.ok(operation, command_id="same-id", confirm_token=token) == receipt
        assert calls == [action]
