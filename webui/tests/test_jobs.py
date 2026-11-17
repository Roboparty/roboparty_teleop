"""Portable job lifecycle tests. No device/network commands."""
import asyncio
import sys

import pytest

from rp_webui import modes
from rp_webui.jobs import CommandTimeout, JobManager


def test_process_output_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)

    async def scenario():
        jobs = JobManager(lambda *_: None)
        result = await jobs.run_command([sys.executable, "-u", "-c", "print('hello')"])
        assert result.returncode == 0 and "hello" in result.stdout
        assert list(tmp_path.glob("*.log"))
        with pytest.raises(CommandTimeout):
            await jobs.run_command([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.1)
        assert not jobs._processes
        await jobs.shutdown()
    asyncio.run(scenario())


def test_shutdown_cleans_running_command(tmp_path, monkeypatch):
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)
    async def scenario():
        jobs = JobManager(lambda *_: None)
        processes = []
        async def work():
            process = await jobs.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
            processes.append(process)
            await process.wait()
        ident = jobs.start(group="data", kind="process", operation=work)
        await asyncio.sleep(0.05)
        await jobs.shutdown()
        assert processes and processes[0].proc.poll() is not None
        assert jobs.records[ident]["status"] == "interrupted"
    asyncio.run(scenario())


def test_job_lifecycle_conflict_and_error():
    async def scenario():
        jobs = JobManager(lambda *_: None)
        event = asyncio.Event()

        async def work():
            await event.wait()
            return {"value": 1}

        first = jobs.start(group="data", kind="test", operation=work)
        with pytest.raises(RuntimeError):
            jobs.start(group="data", kind="duplicate", operation=work)
        assert jobs.busy("data")
        event.set()
        await asyncio.sleep(0.01)
        assert jobs.records[first]["result"] == {"value": 1}
        assert not jobs.busy("data")

        async def fail():
            raise ValueError("expected failure")
        second = jobs.start(group="data", kind="error", operation=fail)
        await asyncio.sleep(0.01)
        assert jobs.records[second]["status"] == "failed"
        assert jobs.records[second]["message"] == "expected failure"
        await jobs.shutdown()
    asyncio.run(scenario())


def test_command_output_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)
    async def scenario():
        jobs = JobManager(lambda *_: None)
        result = await jobs.run_command([sys.executable, "-u", "-c", "print('x'*400000)"])
        assert result.returncode == 0
        assert len(result.stdout) <= 262144
        await jobs.shutdown()
    asyncio.run(scenario())


def test_command_timeout_is_unknown_not_success():
    async def scenario():
        jobs = JobManager(lambda *_: None)
        async def uncertain():
            raise CommandTimeout("test-command.log")
        ident = jobs.start(group="device", kind="remote", operation=uncertain)
        await asyncio.sleep(0.01)
        assert jobs.records[ident]["status"] == "unknown"
        assert jobs.records[ident]["log_path"] == "test-command.log"
        await jobs.shutdown()
    asyncio.run(scenario())


def test_shutdown_before_task_first_tick():
    async def scenario():
        jobs = JobManager(lambda *_: None)
        async def work():
            await asyncio.Event().wait()
        ident = jobs.start(group="device", kind="waiting", operation=work)
        await jobs.shutdown()
        assert jobs.records[ident]["status"] == "interrupted"
    asyncio.run(scenario())


def test_shutdown_marks_pending_task_interrupted():
    async def scenario():
        jobs = JobManager(lambda *_: None)
        async def work():
            await asyncio.Event().wait()
        ident = jobs.start(group="device", kind="waiting", operation=work)
        await asyncio.sleep(0)
        await jobs.shutdown()
        assert jobs.records[ident]["status"] == "interrupted"
    asyncio.run(scenario())


def test_interactive_command_answers_prompt_and_masks_echo(tmp_path, monkeypatch):
    # The child echoes what it reads, like a remote terminal with echo on: the secret must
    # still never reach the in-memory output or the log file.
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)
    child = ("import sys; print('[sudo] password for robo: ', flush=True); "
             "line = sys.stdin.readline().strip(); print('echo:' + line, flush=True); "
             "print('ok' if line == 's3cret' else 'Sorry, try again.', flush=True)")

    async def scenario():
        jobs = JobManager(lambda *_: None)
        sent = []
        def respond(text):
            if not sent and "password for" in text:
                sent.append(True)
                return b"s3cret\n"
        result = await jobs.run_interactive([sys.executable, "-u", "-c", child], responder=respond,
                                            timeout=10, redact=("s3cret",))
        assert result.returncode == 0 and "ok" in result.stdout and sent == [True]
        assert "s3cret" not in result.stdout and "echo:******" in result.stdout
        assert "s3cret" not in "".join(p.read_text() for p in tmp_path.glob("*.log*"))
        assert not jobs._processes
        await jobs.shutdown()
    asyncio.run(scenario())


def test_redaction_does_not_mangle_words_containing_the_secret(tmp_path, monkeypatch):
    # Field case: a password equal to a common word must not be masked inside paths/commands.
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path)
    child = ("print('/home/robo/rp1 --robot-only [sudo] password for robo: '); "
             "print('robo'); print('prompt: robo')")

    async def scenario():
        jobs = JobManager(lambda *_: None)
        result = await jobs.run_interactive([sys.executable, "-u", "-c", child], responder=lambda _t: None,
                                            timeout=10, redact=("robo",))
        assert "/home/robo/rp1 --robot-only [sudo] password for robo:" in result.stdout
        assert result.stdout.splitlines()[1:] == ["******", "prompt: ******"]
        await jobs.shutdown()
    asyncio.run(scenario())
