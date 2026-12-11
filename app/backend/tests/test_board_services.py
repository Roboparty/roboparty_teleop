"""Unit and API workflow tests for guarded board-side service start/stop over SSH."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import pytest

from rp_app.config import RobotConfig, load_config
from rp_app.contracts import OperatorView
from rp_app.gateway.app import AppRuntime, create_app
from rp_app.robotlink import (
    BoardServiceManager,
    BoardServiceOutcome,
    CommandRunResult,
    RecordingStatusFact,
    RobotLinkService,
)
from rp_app.robotlink.board_diagnostics import (
    extract_session_log_failure,
    extract_start_failure,
)
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError


def _screen_out(sessions: list[str]) -> str:
    if not sessions:
        return "__RP_APP_SCREEN__\nNo Sockets found in /run/screen/S-robo.\n"
    lines = ["__RP_APP_SCREEN__", "There are screens on:"]
    for i, name in enumerate(sessions, start=1001):
        lines.append(f"\t{i}.{name}\t(Detached)")
    return "\n".join(lines) + "\n"


async def test_interactive_runner_never_persists_or_returns_pty_transcript(tmp_path: Path) -> None:
    script = r"""
import sys
import time
print('[sudo] password for test: ', end='', flush=True)
password = sys.stdin.readline().strip()
print('raw terminal ' + password[:4], end='', flush=True)
time.sleep(0.1)
print('\x1b[0m' + password[4:], flush=True)
print('Sorry, try again.', flush=True)
sys.exit(1)
"""
    replies = []
    rejected = []

    def responder(output: str) -> bytes | None:
        if not replies and "[sudo] password" in output:
            replies.append(True)
            return b"mock-password\n"
        if "Sorry, try again." in output:
            rejected.append(True)
        return None

    mgr = BoardServiceManager(RobotConfig(), log_dir=tmp_path)
    result = await mgr._run_interactive(
        [sys.executable, "-c", script], responder=responder, timeout_s=5, log_name="board-start",
    )
    assert replies and rejected
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.log_path
    assert Path(result.log_path).read_text() == "Interactive SSH: exit code 1\n"


async def test_check_sessions_states_and_ssh_errors() -> None:
    cfg = RobotConfig()

    # Stopped (clean empty screen -ls)
    mgr = BoardServiceManager(
        cfg,
        command_runner=lambda _argv, _t, _n: CommandRunResult(0, _screen_out([])),
    )
    fact = await mgr.check_sessions()
    assert fact.ssh_ok is True
    assert fact.sessions_known is True
    assert fact.state == "stopped"
    assert all(v is False for v in fact.sessions.values())

    # Partial sessions
    mgr_partial = BoardServiceManager(
        cfg,
        command_runner=lambda _argv, _t, _n: CommandRunResult(
            0, _screen_out(["inference_session", "joy_session"])
        ),
    )
    fact_p = await mgr_partial.check_sessions()
    assert fact_p.state == "partial"
    assert fact_p.sessions["inference_session"] is True
    assert fact_p.sessions["capture_session"] is False

    # SSH Permission denied
    mgr_denied = BoardServiceManager(
        cfg,
        command_runner=lambda _argv, _t, _n: CommandRunResult(
            255, "robo@192.168.137.250: Permission denied (publickey)."
        ),
    )
    fact_d = await mgr_denied.check_sessions()
    assert fact_d.ssh_ok is False
    assert fact_d.state == "unknown"
    assert "ssh-copy-id" in fact_d.message


async def test_start_services_interactive_sudo_and_ego(tmp_path: Path) -> None:
    cfg = RobotConfig()
    check_calls = 0
    seen_argv: list[str] = []
    written_inputs: list[bytes] = []

    def fake_cmd(argv: list[str], _timeout: float, _name: str) -> CommandRunResult:
        nonlocal check_calls
        check_calls += 1
        # Pre-check: stopped; post-check: all 4 running
        if check_calls == 1:
            return CommandRunResult(0, _screen_out([]))
        return CommandRunResult(0, _screen_out(list(cfg.sessions)))

    def fake_interactive(
        argv: list[str],
        responder,
        _timeout: float,
        _name: str,
    ) -> CommandRunResult:
        nonlocal seen_argv
        seen_argv = argv
        reply = responder("[sudo] password for robo: ")
        assert reply == b"secret_pw\n"
        written_inputs.append(reply)
        # Second poll with same output must not send password twice.
        assert responder("[sudo] password for robo: ") is None
        return CommandRunResult(0, "started ok\n", log_path=str(tmp_path / "start.log"))

    mgr = BoardServiceManager(
        cfg,
        log_dir=tmp_path,
        command_runner=fake_cmd,
        interactive_runner=fake_interactive,
    )
    outcome, fact = await mgr.start_services(ego=True, password="secret_pw")
    assert outcome.status == "succeeded"
    assert fact.state == "running"
    assert "-tt" in seen_argv
    assert "BatchMode=yes" in seen_argv
    assert "StrictHostKeyChecking=yes" in seen_argv
    assert "--capture --ego" in seen_argv[-1]
    assert "secret_pw" not in outcome.message


async def test_start_services_refuses_duplicate_when_sessions_exist() -> None:
    cfg = RobotConfig()
    interactive_called = False

    def fake_cmd(_argv: list[str], _t: float, _n: str) -> CommandRunResult:
        return CommandRunResult(0, _screen_out(["capture_session"]))

    def fake_interactive(*_args):
        nonlocal interactive_called
        interactive_called = True
        return CommandRunResult(0, "")

    mgr = BoardServiceManager(cfg, command_runner=fake_cmd, interactive_runner=fake_interactive)
    outcome, fact = await mgr.start_services(ego=False, password="robo")
    assert outcome.status == "failed"
    assert "拒绝重复启动" in outcome.message
    assert fact.state == "partial"
    assert not interactive_called


async def test_start_services_wrong_sudo_password_aborts_cleanly() -> None:
    cfg = RobotConfig()

    def fake_cmd(_argv: list[str], _t: float, _n: str) -> CommandRunResult:
        return CommandRunResult(0, _screen_out([]))

    def fake_interactive(_argv, responder, _t, _n) -> CommandRunResult:
        assert responder("[sudo] password for robo: ") == b"badpw\n"
        assert responder("[sudo] password for robo: \nSorry, try again.\n") == b"\x03"
        return CommandRunResult(1, "Sorry, try again.\n")

    mgr = BoardServiceManager(cfg, command_runner=fake_cmd, interactive_runner=fake_interactive)
    outcome, _ = await mgr.start_services(ego=True, password="badpw")
    assert outcome.status == "failed"
    assert "密码错误" in outcome.message


async def test_start_and_stop_timeout_report_unknown_without_retry() -> None:
    cfg = RobotConfig()
    start_calls = 0

    def fake_cmd(argv: list[str], _t: float, _n: str) -> CommandRunResult:
        if "stop_rp1_teleop.sh" in argv[-1]:
            return CommandRunResult(-1, "", log_path="/tmp/stop.log", timed_out=True)
        return CommandRunResult(0, _screen_out([]))

    def fake_interactive(_argv, _resp, _t, _n) -> CommandRunResult:
        nonlocal start_calls
        start_calls += 1
        return CommandRunResult(-1, "", log_path="/tmp/start.log", timed_out=True)

    mgr = BoardServiceManager(cfg, command_runner=fake_cmd, interactive_runner=fake_interactive)
    outcome, fact = await mgr.start_services(ego=True, password="robo")
    assert start_calls == 1
    assert outcome.status == "unknown"
    assert fact.state == "unknown"
    assert "禁止自动重试" in outcome.message

    # Stop timeout also returns unknown without retry
    stop_calls = 0

    def fake_stop_cmd(argv: list[str], _t: float, _n: str) -> CommandRunResult:
        nonlocal stop_calls
        if "stop_rp1_teleop.sh" in argv[-1]:
            stop_calls += 1
            return CommandRunResult(-1, "", log_path="/tmp/stop.log", timed_out=True)
        return CommandRunResult(0, _screen_out(list(cfg.sessions)))

    mgr2 = BoardServiceManager(cfg, command_runner=fake_stop_cmd)
    stop_outcome, stop_fact = await mgr2.stop_services(before_stop=lambda _fact: None)
    assert stop_calls == 1
    assert stop_outcome.status == "unknown"
    assert stop_fact.state == "unknown"


def _claim(client: TestClient, cid: str = "cli-board") -> dict[str, str]:
    r = client.post("/api/v1/operator/claim", headers={"X-RP-Client-Id": cid})
    assert r.status_code == 200
    return {"X-RP-Client-Id": cid}


def test_api_board_services_guards_confirm_and_wizard_step4(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    app = create_app(cfg, fast_mock=True)
    with TestClient(app) as client:
        headers = _claim(client)

        # Initial mock state: board services running, teleop not started.
        snap = client.get("/api/v1/state").json()
        assert snap["capture"]["board_services"]["state"] == "running"
        assert snap["capture"]["board_services"]["default_ego"] is False
        assert snap["capture"]["board_services"]["can_start"] is False
        assert snap["capture"]["board_services"]["can_stop"] is True
        assert snap["capture"]["more"]["stop_board_services"]["enabled"] is True

        # Starting teleop (select_device) blocks stop_board_services.
        r = client.post(
            "/api/v1/commands/select_device",
            headers=headers,
            json={"args": {"device": "pico"}},
        )
        assert r.status_code == 200

        snap = client.get("/api/v1/state").json()
        assert snap["capture"]["board_services"]["can_stop"] is False
        assert "退出本机遥操" in (snap["capture"]["board_services"]["stop_reason"] or "")
        assert snap["capture"]["more"]["stop_board_services"]["enabled"] is False

        r_blocked = client.post("/api/v1/commands/board_services_stop", headers=headers, json={"args": {}})
        assert r_blocked.status_code == 409
        assert r_blocked.json()["code"] == "TELEOP_RUNNING"

        # Walk through End-Batch Wizard steps 1 -> 2 -> 3 -> 4 (stop board services).
        assert client.post("/api/v1/commands/wizard_open", headers=headers, json={"args": {}}).status_code == 200
        assert (
            client.post(
                "/api/v1/commands/wizard_set",
                headers=headers,
                json={"args": {"field": "robotSupported", "value": True}},
            ).status_code
            == 200
        )
        assert client.post("/api/v1/commands/exit_teleop", headers=headers, json={"args": {}}).status_code == 200

        # Now stop_board_services requires 409 confirmation first.
        r_confirm = client.post("/api/v1/commands/board_services_stop", headers=headers, json={"args": {}})
        assert r_confirm.status_code == 409
        token = r_confirm.json()["confirm"]["token"]

        r_stop = client.post(
            "/api/v1/commands/board_services_stop",
            headers=headers,
            json={"confirm_token": token, "args": {}},
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["data"]["status"] == "succeeded"

        # Wizard step 4 board_closed is auto-checked and board services state is stopped.
        snap = client.get("/api/v1/state").json()
        assert snap["capture"]["wizard"]["board_closed"] is True
        assert snap["capture"]["board_services"]["state"] == "stopped"
        assert snap["capture"]["board_services"]["can_start"] is True
        stopped_link = next(c for c in snap["capture"]["checks"] if c["id"] == "link")
        assert stopped_link["pass"] is False
        assert all(a["label"] != "查看诊断" for a in stopped_link.get("actions", []))

        # Close wizard, then start board services with default ego=False from web API.
        assert client.post("/api/v1/commands/wizard_close", headers=headers, json={"args": {}}).status_code == 200
        r_start = client.post(
            "/api/v1/commands/board_services_start",
            headers=headers,
            json={"args": {}},
        )
        assert r_start.status_code == 200
        assert r_start.json()["data"]["status"] == "succeeded"
        assert r_start.json()["data"]["ego"] is False

        snap = client.get("/api/v1/state").json()
        assert snap["capture"]["board_services"]["state"] == "running"
        link_item = next(c for c in snap["capture"]["checks"] if c["id"] == "link")
        assert link_item["pass"] is True
        assert any("start_rp1_teleop.sh --capture" in entry["text"] and "sudo 验证" in entry["text"] for entry in snap["capture"]["log"])


async def test_stop_revalidates_recording_and_blocks_concurrent_starts(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    runtime = AppRuntime(cfg, fast_mock=True)
    workflow = runtime.workflow
    preflight_started = asyncio.Event()
    pause_preflight = False
    finish_preflight = asyncio.Event()
    stop_calls = []

    async def ssh_runner(argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        if name == "board-stop":
            stop_calls.append(argv)
        elif pause_preflight:
            preflight_started.set()
            await finish_preflight.wait()
        return CommandRunResult(0, _screen_out(list(cfg.robot.sessions)))

    manager = BoardServiceManager(cfg.robot, command_runner=ssh_runner)
    robot = RobotLinkService(cfg, runtime._on_robot_status, board_service_manager=manager)
    workflow.robot = robot

    def publish(state: str, *, age_s: float = 0.0) -> None:
        robot.status = RecordingStatusFact(
            state=state, received_mono=time.monotonic() - age_s, probe_available=True,
        )
        workflow.on_robot_status(robot.status)

    try:
        await robot.check_board_services()
        with pytest.raises(WorkflowError) as unknown:
            await workflow.execute_command("board_services_stop")
        assert unknown.value.detail.code == "RECORD_UNKNOWN"
        publish("idle", age_s=cfg.status_timeout_s + 1)
        with pytest.raises(WorkflowError) as stale:
            await workflow.execute_command("board_services_stop")
        assert stale.value.detail.code == "RECORD_UNKNOWN"

        publish("idle")
        runtime.teleop.status = "stopping"
        with pytest.raises(WorkflowError) as stopping:
            await workflow.execute_command("board_services_stop")
        assert stopping.value.detail.code == "TELEOP_RUNNING"
        runtime.teleop.status = "stopped"

        with pytest.raises(ConfirmRequiredError) as confirm:
            await workflow.execute_command("board_services_stop")
        pause_preflight = True
        stop = asyncio.create_task(workflow.execute_command(
            "board_services_stop", confirm_token=confirm.value.prompt.token,
        ))
        # Wait until the manager is inside its awaited SSH preflight.
        try:
            await asyncio.wait_for(preflight_started.wait(), timeout=2)
            for command, args in (
                ("select_device", {"device": "pico"}),
                ("batch_start", {}),
                ("robot_control", {"action": "enable"}),
                ("record_start", {}),
            ):
                with pytest.raises(WorkflowError) as busy:
                    await workflow.execute_command(command, args)
                assert busy.value.detail.code == "BUSY"
            publish("saving")
        finally:
            finish_preflight.set()
            with pytest.raises(WorkflowError) as recording:
                await stop
        assert recording.value.detail.code == "RECORDING_ACTIVE"
        assert stop_calls == []
        assert workflow._board_service_busy_action is None
    finally:
        workflow.shutdown_timers()
        runtime.store.close()


@pytest.mark.parametrize("result", ["failed", "unknown"])
@pytest.mark.parametrize("action", ["start", "stop"])
def test_api_board_service_receipt_preserves_outcome(tmp_path: Path, monkeypatch, action: str, result: str) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    app = create_app(cfg, fast_mock=True)
    robot = app.state.runtime.robot
    operation = f"board_services_{action}"
    calls = []

    async def fake_action(**_kwargs) -> BoardServiceOutcome:
        calls.append(action)
        return BoardServiceOutcome(action, "板端服务", result, "测试结果", "")

    monkeypatch.setattr(robot, f"{action}_board_services", fake_action)
    if action == "start":
        robot._mock_sessions = dict.fromkeys(cfg.robot.sessions, False)
        original_start = robot.start

        async def start_robot_with_no_capture() -> None:
            await original_start()
            robot._connected = False
            robot.status = RecordingStatusFact()
            robot.on_status(robot.status)

        monkeypatch.setattr(robot, "start", start_robot_with_no_capture)

    with TestClient(app) as client:
        headers = _claim(client)
        url = f"/api/v1/commands/{operation}"
        args = {}
        if action == "stop":
            confirmation = client.post(url, headers=headers, json={})
            assert confirmation.status_code == 409
            args["confirm_token"] = confirmation.json()["confirm"]["token"]
        response = client.post(url, headers=headers, json={"command_id": "same-id", **args})
        assert response.status_code == 200
        receipt = response.json()
        assert receipt["status"] == receipt["data"]["status"] == result
        assert receipt["error"]["code"] == f"BOARD_SERVICES_{result.upper()}"
        if result == "unknown":
            assert "重新检查" in receipt["error"]["next_step"]
        assert client.post(url, headers=headers, json={"command_id": "same-id", **args}).json() == receipt
        assert calls == [action]


@pytest.mark.parametrize("capture_reappears", [False, True])
async def test_stop_with_unknown_recording_only_cleans_non_capture_leftovers(
    tmp_path: Path, capture_reappears: bool,
) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    runtime = AppRuntime(cfg, fast_mock=True)
    workflow = runtime.workflow
    sessions = ["inference_session"]
    stop_calls = []

    def ssh_runner(argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        if name == "board-stop":
            stop_calls.append(argv)
            sessions.clear()
            return CommandRunResult(0, "")
        return CommandRunResult(0, _screen_out(sessions))

    manager = BoardServiceManager(cfg.robot, command_runner=ssh_runner)
    robot = RobotLinkService(cfg, runtime._on_robot_status, board_service_manager=manager)
    workflow.robot = robot

    try:
        await robot.check_board_services()
        with pytest.raises(ConfirmRequiredError) as confirm:
            await workflow.execute_command("board_services_stop")
        token = confirm.value.prompt.token
        if capture_reappears:
            sessions.append("capture_session")
            with pytest.raises(WorkflowError) as unknown:
                await workflow.execute_command("board_services_stop", confirm_token=token)
            assert unknown.value.detail.code == "RECORD_UNKNOWN"
            assert stop_calls == []
            assert robot.board_sessions.sessions["capture_session"] is True
        else:
            result = await workflow.execute_command("board_services_stop", confirm_token=token)
            assert result["status"] == "succeeded"
            assert len(stop_calls) == 1
            assert robot.board_sessions.state == "stopped"
    finally:
        workflow.shutdown_timers()
        runtime.store.close()


async def test_start_services_interactive_failure_diagnoses_missing_capture_ego(tmp_path: Path) -> None:
    cfg = RobotConfig()
    check_calls = 0
    diag_argvs: list[list[str]] = []
    start_log = tmp_path / "board-start_test.log"

    def fake_cmd(argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        nonlocal check_calls
        if name == "board-diag":
            diag_argvs.append(argv)
            return CommandRunResult(
                0,
                "__RP_APP_LOG__:capture_session\n"
                "^C\x1b[0m[INFO] [1796788039.401] [rclcpp]: signal_handler(SIGINT/SIGTERM)\x1b[0m\n"
                "\x1b[33m[WARN] [1796815620.351] [rcl]: ROS_LOCALHOST_ONLY is deprecated\x1b[0m\n"
                "\x1b[31m[FATAL] [1796815622.603] [capture]: No EGO connected\x1b[0m\n",
            )
        check_calls += 1
        if check_calls == 1:
            return CommandRunResult(0, _screen_out([]))
        return CommandRunResult(
            0, _screen_out(["inference_session", "joy_session", "dexhand_session"]),
        )

    def fake_interactive(_argv, responder, _timeout: float, _name: str) -> CommandRunResult:
        assert responder("[sudo] password for robo: ") == b"super-secret-pw\n"
        # Simulate PTY exit output with ANSI red error and a leaked secret echo.
        responder(
            "super-secret-pw\n"
            "\x1b[0;31m错误: 采集未就绪；查看 screen -r capture_session，其他组件可能仍在运行\x1b[0m\n"
        )
        start_log.write_text("Interactive SSH: exit code 1\n", encoding="utf-8")
        return CommandRunResult(1, "", log_path=str(start_log))

    mgr = BoardServiceManager(
        cfg,
        log_dir=tmp_path,
        command_runner=fake_cmd,
        interactive_runner=fake_interactive,
    )
    outcome, fact = await mgr.start_services(ego=True, password="super-secret-pw")

    assert outcome.status == "failed"
    assert fact.state == "partial"
    assert "缺少会话: capture_session" in outcome.message
    assert "No EGO connected" in outcome.message
    assert "取消勾选" in outcome.message
    assert "super-secret-pw" not in outcome.message
    assert len(diag_argvs) == 1
    assert "capture_session.log" in diag_argvs[0][-1]
    assert "inference_session.log" not in diag_argvs[0][-1]

    persisted_log = start_log.read_text(encoding="utf-8")
    assert "Interactive SSH: exit code 1" in persisted_log
    assert "missing_sessions: capture_session" in persisted_log
    assert "No EGO connected" in persisted_log
    assert "super-secret-pw" not in persisted_log


async def test_start_services_interactive_failure_before_sessions_uses_safe_hint_only(tmp_path: Path) -> None:
    cfg = RobotConfig()
    diag_calls = 0
    start_log = tmp_path / "board-start_early.log"

    def fake_cmd(_argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        nonlocal diag_calls
        if name == "board-diag":
            diag_calls += 1
        return CommandRunResult(0, _screen_out([]))

    def fake_interactive(_argv, responder, _timeout: float, _name: str) -> CommandRunResult:
        responder("raw-secret-token\n\x1b[0;31m错误: 先运行 ./tools/setup_capture.sh\x1b[0m\n")
        start_log.write_text("Interactive SSH: exit code 1\n", encoding="utf-8")
        return CommandRunResult(1, "", log_path=str(start_log))

    mgr = BoardServiceManager(
        cfg,
        log_dir=tmp_path,
        command_runner=fake_cmd,
        interactive_runner=fake_interactive,
    )
    outcome, fact = await mgr.start_services(ego=True, password="raw-secret-token")

    assert outcome.status == "failed"
    assert fact.state == "stopped"
    assert diag_calls == 0
    assert "./tools/setup_capture.sh" in outcome.message
    assert "缺少会话:" not in outcome.message
    assert "raw-secret-token" not in outcome.message
    assert "raw-secret-token" not in start_log.read_text(encoding="utf-8")


def test_extract_start_failure_strips_ansi_and_ignores_stale_session_errors() -> None:
    msg = extract_start_failure(
        "\x1b[0;31m错误: 采集未就绪；查看 screen -r capture_session\x1b[0m\n",
        1,
        "/tmp/board-start.log",
    )
    assert "\x1b" not in msg
    assert "采集未就绪" in msg

    stale_then_clean = (
        "[FATAL] [1] [capture]: No EGO connected\n"
        "^C[INFO] [2] [rclcpp]: signal_handler(SIGINT/SIGTERM)\n"
        "[INFO] [3] [recorder]: Capture ready (EGO off)\n"
    )
    assert extract_session_log_failure("capture_session", stale_then_clean, ego=True) is None


async def test_link_check_stays_pending_while_board_start_is_busy_even_after_idle_arrives(
    tmp_path: Path,
) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    runtime = AppRuntime(cfg, fast_mock=True)
    workflow = runtime.workflow
    start_entered = asyncio.Event()
    release_start = asyncio.Event()
    sessions: list[str] = []

    async def ssh_runner(_argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        if name == "board-start":
            start_entered.set()
            await release_start.wait()
            sessions[:] = list(cfg.robot.sessions)
            return CommandRunResult(0, "started")
        return CommandRunResult(0, _screen_out(sessions))

    manager = BoardServiceManager(cfg.robot, command_runner=ssh_runner)
    robot = RobotLinkService(cfg, runtime._on_robot_status, board_service_manager=manager)
    workflow.robot = robot

    try:
        robot.status = RecordingStatusFact(state="unknown", received_mono=0.0, probe_available=False)
        workflow.on_robot_status(robot.status)
        await robot.check_board_services()

        start_task = asyncio.create_task(workflow.execute_command("board_services_start", {"ego": False}))
        await start_entered.wait()

        # Simulate DDS /recording/status reporting idle before start_rp1_teleop.sh exits.
        robot.status = RecordingStatusFact(state="idle", received_mono=time.monotonic(), probe_available=True)
        workflow.on_robot_status(robot.status)

        mid_snap = workflow.build_snapshot(1, OperatorView())
        mid_link = next(c for c in mid_snap.capture.checks if c.id == "link")
        assert mid_snap.capture.board_services is not None
        assert mid_snap.capture.board_services.busy_action == "start"
        assert mid_link.pass_ is False

        # Once start completes, link.pass and button state flip together.
        release_start.set()
        res = await start_task
        assert res["status"] == "succeeded"

        done_snap = workflow.build_snapshot(2, OperatorView())
        done_link = next(c for c in done_snap.capture.checks if c.id == "link")
        assert done_snap.capture.board_services is not None
        assert done_snap.capture.board_services.busy is False
        assert done_snap.capture.board_services.can_start is False
        assert done_link.pass_ is True
    finally:
        release_start.set()
        workflow.shutdown_timers()
        runtime.store.close()


async def test_stop_services_reports_dynamic_session_count() -> None:
    cfg = RobotConfig(sessions=("capture_session", "joy_session"))
    sessions = list(cfg.sessions)

    def fake_cmd(argv: list[str], _timeout: float, name: str) -> CommandRunResult:
        if name == "board-stop":
            sessions.clear()
            return CommandRunResult(0, "stopped")
        return CommandRunResult(0, _screen_out(sessions))

    mgr = BoardServiceManager(cfg, command_runner=fake_cmd)
    outcome, fact = await mgr.stop_services(before_stop=lambda _fact: None)
    assert outcome.status == "succeeded"
    assert fact.state == "stopped"
    assert "2 个目标 screen 会话已全部退出" in outcome.message
