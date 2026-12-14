"""BoardServiceManager: screen session checks and guarded start/stop over (fake) SSH."""

from __future__ import annotations

from pathlib import Path
import sys

from rp_app.config import RobotConfig
from rp_app.robotlink import BoardServiceManager, CommandRunResult
from support.robot import BoardShell, screen_out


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
    fact = await BoardServiceManager(cfg, command_runner=BoardShell([])).check_sessions()
    assert fact.ssh_ok is True
    assert fact.sessions_known is True
    assert fact.state == "stopped"
    assert all(v is False for v in fact.sessions.values())

    # Partial sessions
    fact_p = await BoardServiceManager(
        cfg, command_runner=BoardShell(["inference_session", "joy_session"]),
    ).check_sessions()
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
    shell = BoardShell([])  # pre-check: stopped
    seen_argv: list[str] = []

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
        # Second poll with same output must not send password twice.
        assert responder("[sudo] password for robo: ") is None
        shell.sessions = list(cfg.sessions)  # post-check: all sessions running
        return CommandRunResult(0, "started ok\n", log_path=str(tmp_path / "start.log"))

    mgr = BoardServiceManager(
        cfg,
        log_dir=tmp_path,
        command_runner=shell,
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

    def fake_interactive(*_args):
        nonlocal interactive_called
        interactive_called = True
        return CommandRunResult(0, "")

    mgr = BoardServiceManager(cfg, command_runner=BoardShell(["capture_session"]), interactive_runner=fake_interactive)
    outcome, fact = await mgr.start_services(ego=False, password="robo")
    assert outcome.status == "failed"
    assert "拒绝重复启动" in outcome.message
    assert fact.state == "partial"
    assert not interactive_called


async def test_start_services_wrong_sudo_password_aborts_cleanly() -> None:
    cfg = RobotConfig()

    def fake_interactive(_argv, responder, _t, _n) -> CommandRunResult:
        assert responder("[sudo] password for robo: ") == b"badpw\n"
        assert responder("[sudo] password for robo: \nSorry, try again.\n") == b"\x03"
        return CommandRunResult(1, "Sorry, try again.\n")

    mgr = BoardServiceManager(cfg, command_runner=BoardShell([]), interactive_runner=fake_interactive)
    outcome, _ = await mgr.start_services(ego=True, password="badpw")
    assert outcome.status == "failed"
    assert "密码错误" in outcome.message


async def test_start_and_stop_timeout_report_unknown_without_retry() -> None:
    cfg = RobotConfig()
    start_calls = 0

    def fake_cmd(argv: list[str], _t: float, _n: str) -> CommandRunResult:
        if "stop_rp1_teleop.sh" in argv[-1]:
            return CommandRunResult(-1, "", log_path="/tmp/stop.log", timed_out=True)
        return CommandRunResult(0, screen_out([]))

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
        return CommandRunResult(0, screen_out(list(cfg.sessions)))

    mgr2 = BoardServiceManager(cfg, command_runner=fake_stop_cmd)
    stop_outcome, stop_fact = await mgr2.stop_services(before_stop=lambda _fact: None)
    assert stop_calls == 1
    assert stop_outcome.status == "unknown"
    assert stop_fact.state == "unknown"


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
            return CommandRunResult(0, screen_out([]))
        return CommandRunResult(
            0, screen_out(["inference_session", "joy_session", "dexhand_session"]),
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
        return CommandRunResult(0, screen_out([]))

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


async def test_stop_services_reports_dynamic_session_count() -> None:
    cfg = RobotConfig(sessions=("capture_session", "joy_session"))
    mgr = BoardServiceManager(cfg, command_runner=BoardShell(cfg.sessions))
    outcome, fact = await mgr.stop_services(before_stop=lambda _fact: None)
    assert outcome.status == "succeeded"
    assert fact.state == "stopped"
    assert "2 个目标 screen 会话已全部退出" in outcome.message
