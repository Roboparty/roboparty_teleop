import os
from pathlib import Path
import queue
import threading
from types import SimpleNamespace

from evdev import InputEvent
import pytest

from rp_teleop.control import gamepad
from rp_teleop.live_config import LiveConfig


def packet(kind, code, value, sec=1):
    return InputEvent(sec, 0, kind, code, value)


def run_worker(monkeypatch, connections, *, capacity=256, grab=True, grab_error=False, hat=False):
    config = LiveConfig.load("configs/teleop/pnlink.yaml").gamepad
    pending = list(connections)
    opened = []

    class Stop(threading.Event):
        def wait(self, timeout=None):
            if not pending:
                self.set()
            return self.is_set()

    class Device:
        def __init__(self, path):
            self.packets, self.held = pending.pop(0)
            self.fd, writer = os.pipe()
            os.close(writer)
            self.grabs = []
            self.closed = False
            opened.append(self)

        def capabilities(self):
            if hat:
                return {1: [code for code in config["buttons"] if code != 545],
                        3: [(17, SimpleNamespace(value=int(545 in self.held)))]}
            return {1: list(config["buttons"])}

        def active_keys(self):
            return self.held

        def grab(self):
            if grab_error:
                raise OSError("busy")
            self.grabs.append(True)

        def ungrab(self):
            self.grabs.append(False)

        def read(self):
            if self.packets is None:
                raise OSError("disconnected")
            result, self.packets = self.packets, None
            return iter(result)

        def close(self):
            os.close(self.fd)
            self.closed = True

    monkeypatch.setattr(gamepad, "InputDevice", Device)
    monkeypatch.setattr(gamepad, "find_devices", lambda name: [Path("/fake/gamepad")])
    monkeypatch.setattr(gamepad, "fcntl", SimpleNamespace(ioctl=lambda *args: None))
    monkeypatch.setattr(gamepad, "time", SimpleNamespace(CLOCK_MONOTONIC=1, monotonic_ns=lambda: 1))
    events, stop = queue.Queue(maxsize=capacity), Stop()
    gamepad.gamepad_worker(config, events, stop, grab=grab)
    assert all(device.closed for device in opened)
    assert all(device.grabs == ([True, False] if grab and not grab_error else []) for device in opened)
    return [events.get_nowait() for _ in range(events.qsize())], opened


def test_physical_mapping_repeat_release_unmapped_and_axes(monkeypatch):
    packets = []
    for code in (304, 307, 305, 308, 545):
        packets.extend(packet(1, code, value) for value in (1, 1, 2, 0))
    packets.extend([packet(1, 311, 1), packet(3, 0, 32767), packet(1, 172, 1), packet(1, 316, 1)])
    events, _ = run_worker(monkeypatch, [(packets, [])])
    assert [event.action for event in events] == ["A", "X", "RECORD_START", "RECORD_STOP", "C"]
    assert all(event.source == "gamepad" for event in events)
    assert [event.sequence for event in events] == list(range(1, 6))


def test_dpad_axis_repeat_release_and_reconnect(monkeypatch):
    first = [packet(3, 17, value) for value in (-1, 0, 1, 1, 0, 1)]
    second = [packet(3, 17, value) for value in (1, 1, 0, 1)]
    events, opened = run_worker(monkeypatch, [(first, []), (second, [545])], hat=True)
    assert len(opened) == 2
    assert [(event.sequence, event.action) for event in events] == [(1, "C"), (2, "C"), (3, "C")]


def test_initial_hold_and_queued_events_require_fresh_press(monkeypatch):
    packets = [packet(1, 305, 1, sec=0), packet(1, 305, 0, sec=0),
               packet(1, 304, 1), packet(1, 304, 2), packet(1, 304, 0), packet(1, 304, 1)]
    events, _ = run_worker(monkeypatch, [(packets, [304])], grab=False)
    assert [event.action for event in events] == ["A"]


@pytest.mark.parametrize("dropped", [False, True])
def test_reconnect_resynchronizes_held_keys_and_preserves_sequence(monkeypatch, dropped):
    first = [packet(1, 304, 1)]
    if dropped:
        first.extend([packet(0, 3, 0), packet(1, 305, 1), packet(0, 0, 0)])
    second = [packet(1, 305, 1), packet(1, 305, 0), packet(1, 305, 1)]
    events, opened = run_worker(monkeypatch, [(first, []), (second, [305])])
    assert len(opened) == 2
    assert [(event.sequence, event.action) for event in events] == [(1, "A"), (2, "RECORD_START")]


def test_queue_overflow_stops_and_closes_device(monkeypatch, capsys):
    packets = [packet(1, 304, 1), packet(1, 307, 1)]
    events, _ = run_worker(monkeypatch, [(packets, [])], capacity=1)
    assert [event.action for event in events] == ["A"]
    assert "queue overflow; stopping" in capsys.readouterr().out


def test_busy_device_closes_without_dispatch(monkeypatch, capsys):
    events, _ = run_worker(monkeypatch, [([packet(1, 304, 1)], [])], grab_error=True)
    assert not events
    assert "busy; retrying; keyboard remains available" in capsys.readouterr().out


def test_missing_device_wait_is_interruptible(monkeypatch, capsys):
    config = LiveConfig.load("configs/teleop/pnlink.yaml").gamepad
    monkeypatch.setattr(gamepad, "find_devices", lambda _: [])
    stop = threading.Event()
    monkeypatch.setattr(stop, "wait", lambda _: stop.set())
    gamepad.gamepad_worker(config, queue.Queue(), stop)
    assert "waiting for device" in capsys.readouterr().out


@pytest.mark.parametrize("document", [None, {"butons": {}}, {"enabled": "true"},
                                    {"name": 123}, {"address": "old"}, {"enabled": True},
                                    {"buttons": {"304": "A"}}, {"buttons": {True: "A"}},
                                    {"buttons": {768: "A"}}, {"buttons": {304: "INVALID"}},
                                    {"buttons": {304: []}}])
def test_invalid_gamepad_configuration(document):
    with pytest.raises(ValueError, match="gamepad"):
        gamepad.gamepad_settings(document, {"A"})


def test_gamepad_mapping_shared_across_live_sources():
    configs = [LiveConfig.load(f"configs/teleop/{name}.yaml")
               for name in ("pico", "pico_skeleton", "pnlink", "pn_demo")]
    assert all(config.gamepad == configs[0].gamepad for config in configs)
    assert not configs[0].gamepad["enabled"]
    assert configs[0].gamepad["buttons"] == {
        304: "A", 307: "X", 305: "RECORD_START", 308: "RECORD_STOP", 545: "C"}


def test_find_devices_matches_full_name_without_mac(monkeypatch, tmp_path):
    for number, name in enumerate(("Xbox Wireless Controller", "Other Controller",
                                   "Xbox Wireless Controller Extra", "Xbox Wireless Controller")):
        device = tmp_path / f"event{number}" / "device"
        device.mkdir(parents=True)
        (device / "name").write_text(name + "\n")
    monkeypatch.setattr(gamepad, "Path", lambda value: tmp_path if value == "/sys/class/input" else Path(value))
    assert gamepad.find_devices("Xbox Wireless Controller") == [Path("/dev/input/event0"), Path("/dev/input/event3")]


def test_multiple_named_devices_wait_without_opening(monkeypatch, capsys):
    config = LiveConfig.load("configs/teleop/pnlink.yaml").gamepad
    monkeypatch.setattr(gamepad, "find_devices", lambda _: [Path("/fake/one"), Path("/fake/two")])
    monkeypatch.setattr(gamepad, "InputDevice", lambda _: pytest.fail("must not choose an arbitrary device"))
    stop = threading.Event()
    monkeypatch.setattr(stop, "wait", lambda _: stop.set())
    gamepad.gamepad_worker(config, queue.Queue(), stop)
    assert "multiple devices named" in capsys.readouterr().out
