"""Local terminal contracts: real CLI/keyboard/config, no ROS or device connection."""
import asyncio
import json
import os
import signal
import subprocess
import sys

import pytest

from rp_webui import modes, teleop
from rp_webui.devices import DeviceService
from rp_webui.parser import LogParser, initial_state


CORE_PYTHON = modes.TELEOP_DIR / ".venv/bin/python"


def core_run(script, *args, input=None):
    if not CORE_PYTHON.is_file():
        pytest.skip("rp_teleop local Python environment is not installed")
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return subprocess.run([str(CORE_PYTHON), "-I", "-c", script, *map(str, args)],
                          input=input, capture_output=True, text=True, env=env, timeout=20, check=True)


@pytest.mark.parametrize("mode", modes.MODES, ids=lambda mode: mode.id)
def test_generated_config_matches_real_loader(tmp_path, mode):
    original = modes.TELEOP_DIR / mode.config
    before = original.read_bytes()
    generated = modes.runtime_config(mode, "terminal_contract", out_dir=tmp_path)
    result = core_run('''
import json, sys
from dataclasses import asdict
from rp_teleop.live_config import LiveConfig
original = asdict(LiveConfig.load(sys.argv[1]))
generated = asdict(LiveConfig.load(sys.argv[2]))
original["recording"]["task"] = "terminal_contract"
assert original == generated, [(key, original[key], generated[key]) for key in original if original[key] != generated[key]]
print("config equivalent")
''', original, generated)
    assert "config equivalent" in result.stdout
    assert original.read_bytes() == before


@pytest.mark.parametrize("enabled", [False, True])
def test_web_flags_match_real_cli_defaults(enabled):
    options = modes.LaunchOptions.parse({"mode": "pnlink", **dict.fromkeys(
        ("dj06", "gamepad", "publish", "recording"), enabled)})
    result = core_run('''
import json, sys
from types import SimpleNamespace
from rp_teleop import __main__ as cli
# Execute the actual argparse entrypoint, replacing only session construction:
# no worker, ROS node, preview server or SDK is started.
def from_config(path, **kwargs):
    print(json.dumps(kwargs))
    return SimpleNamespace(config=None, observer=SimpleNamespace(config=None), live=None,
                           run=lambda: None, request_stop=lambda: None)
cli.TeleopSession = SimpleNamespace(from_config=from_config)
sys.argv = ["rp_teleop", "--config", "unused", *sys.argv[1:]]
cli.main()
''', *options.flags())
    assert json.loads(result.stdout) == dict.fromkeys(
        ("dj06_enabled", "gamepad_enabled", "initial_e", "recording_enabled"), enabled)
    if not enabled:
        assert modes.LaunchOptions.parse({"mode": "pnlink"}).flags() == []


@pytest.mark.parametrize("key", ["dj06", "gamepad", "publish", "recording"])
@pytest.mark.parametrize("value", ["false", 1, None])
def test_launch_options_reject_non_boolean_flags(key, value):
    with pytest.raises(ValueError, match="布尔值"):
        modes.LaunchOptions.parse({"mode": "pnlink", key: value})


@pytest.mark.skipif(os.name != "posix", reason="real keyboard uses POSIX stdin")
def test_web_keys_decoded_by_actual_redirected_keyboard():
    result = core_run('''
import json, queue, threading
from rp_teleop.control.keyboard import keyboard_worker
q, stop = queue.Queue(), threading.Event()
keyboard_worker(q, stop)
rows = []
while not q.empty():
    event = q.get_nowait()
    rows.append(event.action)
print(json.dumps(rows))
assert stop.is_set()
''', input=(b"".join(teleop.KEYS.values()) + teleop.ESC).decode())
    assert json.loads(result.stdout.splitlines()[-1]) == [
        "A", "X", "E", "RECORD_START", "RECORD_STOP", "C", "N", "F", "R", "STOP"]


def test_publication_revoked_does_not_claim_recording_stopped():
    state = initial_state(publish=True, recording=True)
    state["recording"]["state"] = "recording"
    parser = LogParser(state)
    parser.feed("[control] action=STOP result=publication-revoked; shutting down")
    assert not state["publish"]
    assert state["stop_requested_by_teleop"]
    assert state["recording"]["state"] == "recording"
    notices = parser.feed("[recording] teleop exited; robot recording may still be active")
    assert any(n["level"] == "error" for n in notices)


@pytest.mark.parametrize("code", [1, -15])
def test_stop_does_not_mask_nonzero_exit(code):
    runner = teleop.TeleopRunner(lambda *_: None)
    runner.status = "stopping"
    runner._we_stopped = True
    runner._on_exit(code)
    assert runner.status == "failed"
    assert runner.exit_code == code


def test_clean_parent_exit_still_reports_forced_worker_shutdown():
    runner = teleop.TeleopRunner(lambda *_: None)
    runner.status = "stopping"
    runner._we_stopped = True
    runner.parser.feed("rp-pnlink-source: forced shutdown after timeout")
    runner._on_exit(0)
    assert runner.status == "exited" and runner.exit_code == 0
    assert "已被强制结束" in runner.message


def test_stop_request_blocks_keys_and_handles_exit_before_task_runs():
    async def scenario():
        runner = teleop.TeleopRunner(lambda *_: None)
        runner.status = "running"
        runner.options = modes.LaunchOptions.parse({"mode": "pnlink"})
        assert runner.request_stop()
        assert runner.status == "stopping"
        with pytest.raises(RuntimeError):
            runner.send("follow")
        runner._on_exit(0)  # reader callback wins the scheduling race
        with pytest.raises(RuntimeError):
            runner.start(runner.options)  # old stop task cannot stop a new session
        await asyncio.wait_for(runner._stop_task, 1)
        assert runner.status == "exited"
        assert runner._exited.is_set()
    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX process groups")
def test_stop_cleans_descendants_after_group_leader_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(modes, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(modes, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(teleop, "STOP_STEPS", ((0.05, "SIGINT"), (0.05, "SIGTERM"), (0.05, "SIGKILL")))
    child = '''
import signal, time
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
for name in ("source", "body", "left", "right"):
    print(f"[worker] name={name} ready: test", flush=True)
time.sleep(30)
'''
    parent = f"import subprocess, sys; subprocess.Popen([sys.executable, '-u', '-c', {child!r}])"

    async def scenario():
        runner = teleop.TeleopRunner(lambda *_: None)
        monkeypatch.setattr(runner, "_command", lambda *_: (
            [sys.executable, "-u", "-c", parent], tmp_path))
        runner.start(modes.LaunchOptions.parse({"mode": "pn_demo"}))
        proc = runner.proc
        try:
            async with asyncio.timeout(5):
                while proc.poll() is None or runner.status != "running":
                    await asyncio.sleep(0.01)
            # The exited leader's child is still holding the output pipe open.
            assert not runner._exited.is_set()
            await asyncio.wait_for(runner.shutdown(), 3)
            assert runner.status == "failed" and runner._forced
            assert runner.proc is None
            assert proc.stdin.closed
            async with asyncio.timeout(1):
                while not proc.stdout.closed:
                    await asyncio.sleep(0.01)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=2)
    asyncio.run(scenario())


def test_demo_checks_and_preparation_never_contact_devices(monkeypatch):
    class NoCommands:
        async def run_command(self, *args, **kwargs):
            raise AssertionError("demo must not run device commands")
    def forbidden(*_):
        raise AssertionError("demo must not connect TCP")
    monkeypatch.setattr(DeviceService, "_tcp_check", staticmethod(forbidden))

    async def scenario():
        service = DeviceService(NoCommands(), lambda *_: None)
        result = await service.check("pn_demo")
        assert result["checks"]["robot"]["status"] == "not_applicable"
        assert result["checks"]["pnlink"]["status"] == "not_applicable"
        for method in (service.robot_start, service.robot_stop):
            with pytest.raises(RuntimeError):
                await method()
        options = modes.LaunchOptions.parse({"mode": "pn_demo", "recording": True})
        assert not options.recording
        env = teleop.TeleopRunner(lambda *_: None)._environment(options)
        assert env["ROS_DOMAIN_ID"] == "166" and env["ROS_LOCALHOST_ONLY"] == "1"
        assert "FASTRTPS_DEFAULT_PROFILES_FILE" not in env
    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="bash launcher")
@pytest.mark.parametrize("setup_exit", [0, 7])
def test_launcher_forwards_original_uv_contract_without_network(tmp_path, setup_exit):
    project = tmp_path / "project with spaces"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "ros_environment.sh").write_text(
        f'rp_source_ros() {{ export CONTRACT_SETUP="$1"; return {setup_exit}; }}\n')
    tools = tmp_path / "bin"
    tools.mkdir()
    uv = tools / "uv"
    uv.write_text(f'#!{sys.executable}\nimport json, os, sys\n'
                  'print(json.dumps({"args": sys.argv[1:], "setup": os.environ["CONTRACT_SETUP"], "cwd": os.getcwd()}))\n')
    uv.chmod(0o755)
    config = project / "config with spaces.yaml"
    result = subprocess.run(["bash", str(modes.LAUNCHER), str(project), "pn,dexpilot",
                             str(config), "--publish", "--recording"],
                            env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == setup_exit
    if setup_exit:
        assert not result.stdout  # uv must not run after failed ROS setup
    else:
        output = json.loads(result.stdout)
        assert output == {"args": ["run", "--locked", "--inexact", "--extra", "pn", "--extra", "dexpilot",
                                    "python", "-m", "rp_teleop", "--config", str(config), "--publish", "--recording"],
                          "setup": str(project), "cwd": str(project)}
