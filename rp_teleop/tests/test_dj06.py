import os
import queue
import threading
from types import SimpleNamespace

import pytest

from rp_teleop.control import dj06
from rp_teleop.control.dj06 import GestureDecoder
from rp_teleop.live_config import LiveConfig
from pathlib import Path


def test_dj06_swipe_decoder():
    decoder = GestureDecoder(swipe_threshold=10)
    assert decoder.feed(3, 57, 1) is None
    decoder.feed(3, 53, 10)
    decoder.feed(3, 54, 10)
    decoder.feed(0, 0, 0)
    # Release can precede the final coordinates in the same evdev frame.
    assert decoder.feed(3, 57, -1) is None
    decoder.feed(3, 53, 30)
    assert decoder.feed(0, 0, 0) == "RIGHT"
    assert decoder.feed(0, 0, 0) is None


def test_dj06_dropped_frame_is_ignored():
    decoder = GestureDecoder(swipe_threshold=10)
    assert decoder.feed(0, 3, 0) is None
    decoder.feed(3, 57, 1)
    decoder.feed(3, 53, 10)
    decoder.feed(3, 54, 10)
    decoder.feed(0, 0, 0)
    assert decoder.feed(3, 57, -1) is None
    assert decoder.feed(0, 0, 0) is None


def swipe(dx, dy):
    return [(3, 57, 1), (3, 53, 500), (3, 54, 500), (0, 0, 0),
            (3, 57, -1), (3, 53, 500 + dx), (3, 54, 500 + dy), (0, 0, 0)]


@pytest.mark.parametrize("dx,dy,direction", ((200, 0, "LEFT"), (-200, 0, "RIGHT"),
                                          (0, 200, "UP"), (0, -200, "DOWN")))
def test_pn_swipes_match_old_demo(dx, dy, direction):
    decoder = GestureDecoder(invert_x=True)
    decoded = [decoder.feed(*event) for event in swipe(dx, dy)]
    assert [value for value in decoded if value] == [direction]


def test_touch_returns_to_start_is_not_a_tap():
    decoder = GestureDecoder()
    for event in swipe(0, 0)[:4]:
        decoder.feed(*event)
    decoder.feed(3, 53, 700)
    decoder.feed(0, 0, 0)
    decoder.feed(3, 53, 500)
    decoder.feed(3, 57, -1)
    assert decoder.feed(0, 0, 0) is None


def test_pn_buttons_and_swipes_dispatch_independently(monkeypatch, capsys):
    config = LiveConfig.load("configs/teleop/pnlink.yaml").dj06
    assert not config["enabled"] and config["buttons"] == {114: "A", 116: "X"}
    packets = [(1, 114, 1), (1, 114, 2), (1, 114, 0), (1, 116, 1), (1, 116, 0)]
    for dx, dy in ((0, 200), (0, -200), (200, 0), (-200, 0), (0, 0)):
        packets.extend(swipe(dx, dy))
    packets.extend([(1, 115, 1), (1, 113, 1), (0, 3, 0), (1, 114, 1), (0, 0, 0)])
    read_fd, write_fd = os.pipe()
    opened, grabs = [], []

    def open_input(path, flags):
        fd = os.dup(read_fd)
        opened.append(fd)
        return fd

    events, stop = queue.Queue(), threading.Event()
    try:
        os.write(write_fd, b"".join(dj06.EVENT.pack(0, 0, *packet) for packet in packets))
        os.close(write_fd)
        write_fd = None
        monkeypatch.setattr(dj06, "find_devices", lambda _: [Path("/fake/dj06")])
        monkeypatch.setattr(dj06, "os", SimpleNamespace(
            open=open_input, read=os.read, close=os.close, O_RDONLY=os.O_RDONLY, O_NONBLOCK=os.O_NONBLOCK))
        monkeypatch.setattr(dj06, "fcntl", SimpleNamespace(ioctl=lambda *args: grabs.append(args)))
        dj06.dj06_worker(config, events, stop)
        captured = [events.get_nowait() for _ in range(events.qsize())]
        assert [event.action for event in captured] == ["A", "X", "C", "RECORD_STOP", "RECORD_START"]
        assert [event.sequence for event in captured] == list(range(1, 6))
        assert all(event.source == "dj06" for event in captured)
        assert not stop.is_set()
        assert [call[2] for call in grabs] == [1, 0]
        with pytest.raises(OSError):
            os.fstat(opened[0])
        assert "device disconnected" in capsys.readouterr().out
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


@pytest.mark.parametrize("section,value", (
    ("buttons", {114: "INVALID"}), ("buttons", {"114": "A"}),
    ("mapping", {"CONFIRM": "C"}), ("swipe_invert_x", "true"),
))
def test_invalid_dj06_config_rejected(monkeypatch, section, value):
    from rp_teleop import live_config

    path = Path("configs/teleop/pnlink.yaml").resolve()
    read_document = live_config._document
    document = read_document(path)
    document["dj06"] = read_document((path.parent / document["dj06"]).resolve())
    document["dj06"][section] = value
    monkeypatch.setattr(live_config, "_document", lambda requested: document if requested == path
                        else read_document(requested))
    with pytest.raises(ValueError, match="dj06"):
        LiveConfig.load("configs/teleop/pnlink.yaml")


def test_dj06_mapping_is_shared_across_all_live_sources():
    configs = [LiveConfig.load(f"configs/teleop/{name}.yaml")
               for name in ("pico", "pico_skeleton", "pnlink", "pn_demo")]
    assert all(config.dj06 == configs[0].dj06 for config in configs)
    assert all(config.ros_enabled and not config.initial_e for config in configs)
    assert configs[0].dj06["buttons"] == {114: "A", 116: "X"}
    assert configs[0].dj06["mapping"] == {"DOWN": "C", "LEFT": "RECORD_STOP", "RIGHT": "RECORD_START"}
    for config in configs[:2]:
        assert config.buttons == {"right_primary": "A", "left_primary": "X",
                                  "right_secondary": "RECORD_START", "left_secondary": "RECORD_STOP"}


def test_find_devices_matches_name_and_keeps_input_nodes(monkeypatch, tmp_path):
    for number, name in enumerate(("DJ-06", "Other", "DJ-06", "DJ-06 Extra")):
        device = tmp_path / f"event{number}" / "device"
        device.mkdir(parents=True)
        (device / "name").write_text(name + "\n")
    monkeypatch.setattr(dj06, "Path", lambda value: tmp_path if value == "/sys/class/input" else Path(value))
    assert dj06.find_devices("DJ-06") == [Path("/dev/input/event0"), Path("/dev/input/event2")]
