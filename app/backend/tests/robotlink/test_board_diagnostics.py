"""Board start-failure diagnostics extracted from PTY output and session logs."""

from __future__ import annotations

from rp_app.robotlink.board_diagnostics import extract_session_log_failure, extract_start_failure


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
