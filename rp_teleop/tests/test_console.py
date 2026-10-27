from dataclasses import replace
import os
import queue
import threading
from types import SimpleNamespace

from rp_teleop.control import keyboard
from rp_teleop.control.console import control_reference
from rp_teleop.live_config import LiveConfig


def test_terminal_reference_tracks_active_controls_and_color():
    config = LiveConfig.load("configs/teleop/pnlink.yaml")
    text = control_reference(config)
    assert "TARGET PUBLISH: OFF" in text
    assert "DJ06: OFF" in text and "  DJ06 |" not in text
    assert "RECORDING: OFF (--recording required)" in text
    assert "Start robot recording [disabled; --recording required]" in text
    assert "Start robot recording" in text and "Stop recording and save" in text
    assert "Esc/Ctrl+C" in text and "10-second preparation" in text
    config = replace(config, publish_enabled=True, dj06={**config.dj06, "enabled": True},
                     recording={**config.recording, "enabled": True})
    text = control_reference(config, color=True)
    assert "\033[1;36m" in text and "\033[0m" in text
    assert "ARMED BY FIRST VALID A" in text and "Swipe RIGHT" in text
    assert "Button B" in text and "Show this control reference" in text
    assert "RECORDING: ON" in text and "--recording required" not in text
    pico = control_reference(LiveConfig.load("configs/teleop/pico_skeleton.yaml"))
    assert "PICO CONTROLLERS" in pico and "Right B" in pico and "Left Y" in pico


def test_keyboard_routes_all_shortcuts_including_recording_and_help(monkeypatch):
    read_fd, write_fd = os.pipe()
    events, stop = queue.Queue(), threading.Event()
    try:
        os.write(write_fd, b"axbsenfcrh\x1b")
        os.close(write_fd)
        write_fd = None
        monkeypatch.setattr(keyboard.sys, "stdin", SimpleNamespace(fileno=lambda: read_fd))
        keyboard.keyboard_worker(events, stop)
        assert [events.get_nowait().action for _ in range(events.qsize())] == [
            "A", "X", "RECORD_START", "RECORD_STOP", "E", "N", "F", "C", "R", "HELP", "STOP"]
        assert stop.is_set()
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)
