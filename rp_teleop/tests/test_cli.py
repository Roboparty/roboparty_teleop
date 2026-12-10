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


def test_hardware_gate_blocks_external_buttons_until_unlocked_and_preserves_safety(monkeypatch, capsys):
    with pytest.raises(ValueError, match="require a live"):
        TeleopSession.from_config("configs/teleop/preview.yaml", hardware_gate=True)

    config = LiveConfig.load("configs/teleop/pico.yaml")
    config = replace(config, performance_log=False)
    monkeypatch.setattr(LiveConfig, "load", lambda _: config)
    session = TeleopSession.from_config("configs/teleop/pico.yaml", recording_enabled=True, hardware_gate=True)
    runtime = session.live
    monkeypatch.setattr(runtime, "_health", lambda _: None)
    monkeypatch.setattr(runtime.ros, "publish_once", lambda _: None)

    rec_state = {"state": "idle", "pending": None, "error": "", "request_id": "req-1"}
    start_calls = []
    stop_calls = []

    class FakeRecording:
        def start_recording(self):
            start_calls.append(True)
            rec_state["state"] = "recording"
            return True

        def stop_recording(self):
            stop_calls.append(True)
            rec_state["state"] = "idle"
            return True

        def snapshot(self):
            return dict(rec_state)

        def diagnostics(self):
            return ("recording: fake",)

        def close(self):
            pass

    runtime.recording = FakeRecording()
    try:
        assert runtime.config.hardware_gate is True
        assert runtime.hardware_controls_enabled is False

        # While locked in stand/idle: PICO A, RECORD_START, X (already stand), RECORD_STOP (idle) are all ignored.
        for seq, action in enumerate(("A", "RECORD_START", "X", "RECORD_STOP", "E"), 1):
            runtime.keys.put(ControlEvent(action, "pico", seq, time.monotonic_ns()))
            runtime.tick()
        out = capsys.readouterr().out
        assert out.count("ignored: hardware controls locked") == 5
        assert runtime.policy.mode == "stand"
        assert runtime.policy.enabled is False
        assert not start_calls
        assert not stop_calls

        # Keyboard bridge controls still work while hardware gate is locked.
        runtime.keys.put(ControlEvent("E", "keyboard", 1, time.monotonic_ns()))
        runtime.tick()
        assert runtime.policy.enabled is True

        # Unlock via stdin bridge -> PICO A works, but recording remains blocked
        # during the configured follow transition.
        runtime.keys.put(ControlEvent("HW_UNLOCK", "keyboard", 2, time.monotonic_ns()))
        runtime.tick()
        assert runtime.hardware_controls_enabled is True
        assert "hardware controls unlocked" in capsys.readouterr().out

        runtime.keys.put(ControlEvent("A", "pico", 6, time.monotonic_ns()))
        runtime.keys.put(ControlEvent("RECORD_START", "pico", 7, time.monotonic_ns()))
        runtime.tick()
        assert runtime.policy.mode == "follow"
        assert len(start_calls) == 0
        assert "follow transition in progress" in capsys.readouterr().out

        # After the transition, recording is accepted normally.
        runtime._hardware_follow_ready_ns = 0
        runtime.keys.put(ControlEvent("RECORD_START", "pico", 8, time.monotonic_ns()))
        runtime.tick()
        assert len(start_calls) == 1

        # Re-lock while following & recording: A/RECORD_START blocked, but safety X (restore) and RECORD_STOP still work!
        runtime.keys.put(ControlEvent("HW_LOCK", "keyboard", 3, time.monotonic_ns()))
        runtime.tick()
        assert runtime.hardware_controls_enabled is False
        capsys.readouterr()

        runtime.keys.put(ControlEvent("RECORD_START", "pico", 9, time.monotonic_ns()))
        runtime.tick()
        assert "ignored: hardware controls locked" in capsys.readouterr().out
        assert len(start_calls) == 1

        runtime.keys.put(ControlEvent("RECORD_STOP", "pico", 10, time.monotonic_ns()))
        runtime.keys.put(ControlEvent("X", "pico", 11, time.monotonic_ns()))
        runtime.tick()
        assert len(stop_calls) == 1
        assert runtime.policy.mode == "stand"
    finally:
        session.close()
