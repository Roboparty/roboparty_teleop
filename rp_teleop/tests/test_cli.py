from dataclasses import replace
import sys
import time

import pytest

from rp_teleop import __main__
from rp_teleop.contracts.frames import ControlEvent
from rp_teleop.live_config import LiveConfig
from rp_teleop.runtime.session import TeleopSession


@pytest.mark.parametrize("flags,dj06,gamepad,publish,recording", [
    pytest.param([], False, False, False, False, id="defaults"),
    pytest.param(["--dj06"], True, False, False, False, id="dj06-only"),
    pytest.param(["--gamepad"], False, True, False, False, id="gamepad-only"),
    pytest.param(["--publish"], False, False, True, False, id="publish-only"),
    pytest.param(["--recording"], False, False, False, True, id="recording-only"),
    pytest.param(["--dj06", "--gamepad", "--publish", "--recording"], True, True, True, True, id="all-enabled"),
    pytest.param(["--no-dj06", "--no-gamepad", "--no-publish", "--no-recording"],
                 False, False, False, False, id="all-disabled"),
    pytest.param(["--dj06", "--no-dj06", "--gamepad", "--no-gamepad", "--publish", "--no-publish",
                  "--recording", "--no-recording"], False, False, False, False, id="last-option-wins"),
])
def test_cli_options_apply_before_runtime_construction(monkeypatch, flags, dj06, gamepad, publish, recording):
    captured = []
    original = TeleopSession.from_config

    def from_config(path, **kwargs):
        session = original(path, **kwargs)
        captured.append(session)
        return session

    monkeypatch.setattr(TeleopSession, "from_config", from_config)
    monkeypatch.setattr(TeleopSession, "run", lambda self: None)
    monkeypatch.setattr(sys, "argv", ["rp-teleop", "--config", "configs/teleop/pnlink.yaml"]
                        + flags)
    try:
        __main__.main()
        session = captured[0]
        assert session.live.config.dj06["enabled"] is dj06
        assert any(thread.name == "rp-dj06" for thread in session.live.threads) is dj06
        assert session.live.config.gamepad["enabled"] is gamepad
        assert any(thread.name == "rp-gamepad" for thread in session.live.threads) is gamepad
        assert session.live.config.ros_enabled
        assert session.live.config.initial_e is publish
        assert session.live.ros is not None
        assert session.live.config.recording["enabled"] is recording
        assert (session.live.recording is not None) is recording
        if recording:
            assert not session.live.recording.commands
            assert session.live.recording.snapshot()["pending"] is None
        assert session.live.config.pn["auto_start_capture"] is True
        assert session.live.policy.enabled is publish
    finally:
        for session in captured:
            session.close()


def test_recording_requires_explicit_option_even_when_yaml_enables_it(monkeypatch, capsys):
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    config = replace(config, performance_log=False, recording={**config.recording, "enabled": True})
    monkeypatch.setattr(LiveConfig, "load", lambda _: config)
    session = TeleopSession.from_config("configs/teleop/pnlink.yaml")
    runtime = session.live
    monkeypatch.setattr(runtime, "_health", lambda _: None)
    monkeypatch.setattr(runtime.ros, "publish_once", lambda _: None)
    try:
        assert runtime.config.ros_enabled
        assert not runtime.config.recording["enabled"]
        assert runtime.recording is None
        for source in ("keyboard", "pico", "dj06", "gamepad"):
            for sequence, action in enumerate(("RECORD_START", "RECORD_STOP"), 1):
                runtime.keys.put(ControlEvent(action, source, sequence, time.monotonic_ns()))
                snapshot = runtime.tick()
                assert "recording: disabled (--recording required)" in snapshot.status
        assert capsys.readouterr().out.count("ignored: recording disabled (--recording required)") == 8
    finally:
        session.close()


def test_recording_rejects_preview_and_disabled_ros(monkeypatch):
    with pytest.raises(ValueError, match="require a live"):
        TeleopSession.from_config("configs/teleop/preview.yaml", recording_enabled=True)
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    monkeypatch.setattr(LiveConfig, "load", lambda _: replace(config, ros_enabled=False))
    with pytest.raises(ValueError, match="--recording requires at least one enabled ROS output"):
        TeleopSession.from_config("configs/teleop/pnlink.yaml", recording_enabled=True)


def test_gamepad_requires_live_config_name_and_explicit_flag(monkeypatch):
    with pytest.raises(ValueError, match="require a live"):
        TeleopSession.from_config("configs/teleop/preview.yaml", gamepad_enabled=True)
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    config = replace(config, gamepad={**config.gamepad, "enabled": True})
    monkeypatch.setattr(LiveConfig, "load", lambda _: config)
    session = TeleopSession.from_config("configs/teleop/pnlink.yaml")
    try:
        assert not session.live.config.gamepad["enabled"]
        assert not any(thread.name == "rp-gamepad" for thread in session.live.threads)
    finally:
        session.close()
    config = replace(config, gamepad={**config.gamepad, "name": ""})
    with pytest.raises(ValueError, match="--gamepad requires gamepad.name"):
        TeleopSession.from_config("configs/teleop/pnlink.yaml", gamepad_enabled=True)
