"""Process tests use the installed replay environment and loopback ports only."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from rp_app.qc.viewer import ViewerManager


def replay_config(mock_cfg):
    if not (mock_cfg.teleop_dir / ".venv-replay/bin/python").exists():
        pytest.skip("install rp_teleop replay extra to run native viewer lifecycle tests")
    return replace(mock_cfg, replay_viewer_limit=1, replay_viewer_idle_timeout_s=0.1)


async def port_closed(port):
    try:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return True
    writer.close()
    await writer.wait_closed()
    return False


async def test_native_viewer_is_ready_reused_evicted_and_stopped(mock_cfg):
    manager = ViewerManager(replay_config(mock_cfg), mock=False)
    try:
        first, concurrent = await asyncio.gather(
            manager.open("first", lambda _: "http://127.0.0.1:1/data.rrd"),
            manager.open("first", lambda _: "http://127.0.0.1:1/data.rrd"),
        )
        assert first is concurrent
        assert not await port_closed(first.port)
        # No Python wrapper between the backend and the native server.
        assert "rerun_cli/rerun" in os.readlink(f"/proc/{first.proc.pid}/exe")
        assert await manager.open("first", lambda _: "unused") is first
        second = await manager.open("second", lambda _: "http://127.0.0.1:1/data.rrd")
        assert first.proc.returncode is not None
        assert await port_closed(first.port)
        assert manager.sessions() == {"second"}
        await manager.close("second")
        assert second.proc.returncode is not None
        assert await port_closed(second.port)
        third = await manager.open("third", lambda _: "http://127.0.0.1:1/data.rrd")
        third.last_seen -= 1
        await manager.reap_idle()
        assert not manager.sessions()
        assert await port_closed(third.port)
    finally:
        await manager.stop()


async def test_start_failure_returns_no_viewer_and_no_lock(mock_cfg, monkeypatch):
    from rp_app.qc.viewer import ViewerStartupError
    monkeypatch.setenv("RERUN_CLI_PATH", "/bin/false")
    manager = ViewerManager(replay_config(mock_cfg), mock=False)
    with pytest.raises(ViewerStartupError):
        await manager.open("bad", lambda _: "unused")
    assert not manager.sessions()
    assert manager.get("bad") is None


async def test_cancelled_startup_cleans_up_native_process(mock_cfg, monkeypatch):
    manager = ViewerManager(replay_config(mock_cfg), mock=False)
    spawned = asyncio.Event()
    processes = []

    async def wait_forever(viewer):
        processes.append(viewer)
        spawned.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(manager, "_wait_ready", wait_forever)
    opening = asyncio.create_task(manager.open("cancelled", lambda _: "http://127.0.0.1:1/data.rrd"))
    try:
        await asyncio.wait_for(spawned.wait(), timeout=5)
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert processes[0].proc.returncode is not None
        assert await port_closed(processes[0].port)
        assert not manager.sessions()
    finally:
        opening.cancel()
        await asyncio.gather(opening, return_exceptions=True)
        await manager.stop()


def test_native_viewer_dies_when_backend_is_sigkilled(mock_cfg, tmp_path):
    cfg = replay_config(mock_cfg)
    result = tmp_path / "child.json"
    code = '''
import asyncio, json
from pathlib import Path
from rp_app.config import load_config
from rp_app.qc.viewer import ViewerManager
async def main():
    manager = ViewerManager(load_config(mock_mode=False), mock=False)
    viewer = await manager.open("crash", lambda _: "http://127.0.0.1:1/data.rrd")
    Path(RESULT).write_text(json.dumps({"pid": viewer.proc.pid, "port": viewer.port}))
    await asyncio.Event().wait()
asyncio.run(main())
'''.replace("RESULT", repr(str(result)))
    env = {**os.environ, "RP_TELEOP_DIR": str(cfg.teleop_dir), "PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    native = None
    try:
        deadline = time.monotonic() + 15
        while not result.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert result.exists(), proc.stderr.read(2000) if proc.poll() is not None else "viewer startup timed out"
        native = json.loads(result.read_text())
        proc.kill()
        proc.wait(timeout=5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            stat = Path(f"/proc/{native['pid']}/stat")
            if not stat.exists() or stat.read_text().split()[2] == "Z":
                break
            time.sleep(0.05)
        else:
            pytest.fail("native viewer survived backend SIGKILL")
        import socket
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", native["port"])) != 0:
                    break
            time.sleep(0.05)
        else:
            pytest.fail("native viewer socket remained available after process exit")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if native:
            try:
                os.killpg(native["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.stderr.close()
