from rp_teleop.control.dj06 import GestureDecoder, map_direction
from rp_teleop.contracts.frames import ControlEvent
from rp_teleop.runtime.policy import RuntimePolicy
from rp_teleop.processors.controller import controller_target
from rp_teleop.live_config import LiveConfig
from pathlib import Path


def test_dj06_direction_mapping():
    mapping = {"UP": "A", "DOWN": "X", "RIGHT": "OUTPUT_ON", "LEFT": "OUTPUT_OFF"}
    assert [map_direction(direction, mapping) for direction in ("UP", "DOWN", "RIGHT", "LEFT")] == [
        "A", "X", "OUTPUT_ON", "OUTPUT_OFF"
    ]


def test_dj06_swipe_decoder():
    decoder = GestureDecoder(swipe_threshold=10)
    assert decoder.feed(3, 57, 1) is None
    decoder.feed(3, 53, 10)
    decoder.feed(3, 54, 10)
    decoder.feed(0, 0, 0)
    decoder.feed(3, 53, 30)
    assert decoder.feed(3, 57, -1) == "RIGHT"


def test_dj06_dropped_frame_is_ignored():
    decoder = GestureDecoder(swipe_threshold=10)
    assert decoder.feed(0, 3, 0) is None
    decoder.feed(3, 57, 1)
    decoder.feed(3, 53, 10)
    decoder.feed(3, 54, 10)
    decoder.feed(0, 0, 0)
    assert decoder.feed(3, 57, -1) is None


def test_dj06_output_directions_are_explicit():
    config = LiveConfig.load(Path(__file__).resolve().parents[1] / "configs/teleop/pico.yaml")
    policy = RuntimePolicy(config.preview.stand,
                           {side: controller_target((0, 0), config.controller[side]) for side in ("left", "right")},
                           config.timeout_ns, dict.fromkeys(("body", "left", "right"), 0),
                           output_enabled=True)
    now = 1_000_000_000
    policy.event(ControlEvent("OUTPUT_ON", "dj06", 1, now), now)
    assert policy.enabled is True
    policy.event(ControlEvent("OUTPUT_OFF", "dj06", 2, now + 1), now + 1)
    assert policy.enabled is False
