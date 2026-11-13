"""Rotation retains recent output without cleaning unrelated run files."""

import asyncio
from pathlib import Path
import sys

from rp_webui import logs, modes
from rp_webui.jobs import JobManager
from rp_webui.teleop import TeleopRunner


def test_rotation_keeps_two_backups_and_latest_output(tmp_path):
    path = tmp_path / "run.log"
    unrelated = tmp_path / "old-run.log"
    unrelated.write_text("keep me", encoding="utf-8")
    with logs.RotatingLog(path, max_bytes=100) as log:
        for number in range(6):
            log.write(f"{number}:" + "x" * 70 + "\n")
        # Writes are flushed immediately, not just when closed.
        assert path.read_text(encoding="utf-8").startswith("5:")
    assert (tmp_path / "run.log.1").read_text(encoding="utf-8").startswith("4:")
    assert (tmp_path / "run.log.2").read_text(encoding="utf-8").startswith("3:")
    assert not (tmp_path / "run.log.3").exists()
    assert unrelated.read_text(encoding="utf-8") == "keep me"


def test_output_preserves_unicode_and_partial_lines(tmp_path):
    path = tmp_path / "run.log"
    with logs.RotatingLog(path, max_bytes=1024) as log:
        for text in ["标定", "完成 100%\n", "final without newline", ""]:
            log.write(text)
    assert path.read_text(encoding="utf-8") == "标定完成 100%\nfinal without newline"


def test_task_keeps_final_error_after_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)
    monkeypatch.setattr(logs, "TASK_LOG_BYTES", 16384)

    async def scenario():
        jobs = JobManager(lambda *_: None)
        try:
            result = await jobs.run_command([
                sys.executable, "-u", "-c",
                "import sys; sys.stdout.write('x'*100000); "
                "sys.stdout.flush(); sys.stderr.write('最终错误\\n'); sys.exit(1)"])
            assert result.returncode == 1
            path = Path(result.log_path)
            assert "最终错误" in path.read_text(encoding="utf-8")
            assert path.with_name(path.name + ".1").exists()
            assert path.with_name(path.name + ".2").exists()
            assert not path.with_name(path.name + ".3").exists()
        finally:
            await jobs.shutdown()

    # Child output is decoded as UTF-8 on both Windows and Linux.
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    asyncio.run(scenario())


def test_teleop_rotates_and_keeps_console_prefix(tmp_path):
    runner = TeleopRunner(lambda *_: None, mock=True)
    runner.log_path = tmp_path / "teleop.log"
    runner._log_file = logs.RotatingLog(runner.log_path, max_bytes=200)
    try:
        for _ in range(20):
            runner._append("worker output " + "x" * 60, "teleop")
        runner._system("遥操已结束")
    finally:
        runner._log_file.close()
        runner._log_file = None
    assert "[网页控制台] 遥操已结束" in runner.log_path.read_text(encoding="utf-8")
    assert (tmp_path / "teleop.log.1").exists()
    assert (tmp_path / "teleop.log.2").exists()
