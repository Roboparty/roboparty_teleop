from __future__ import annotations

import numpy as np
import pytest

from roboparty_teleop.contract import (
    BODY_JOINT_NAMES,
    HAND_JOINT_NAMES,
    BodyState,
    ControllerState,
    HandState,
    PoseState,
    TeleopFrame,
)
from pathlib import Path
from types import SimpleNamespace

from roboparty_teleop.tools.pico_topics import (
    HAND_PARENT_INDICES,
    TOPICS,
    PicoTopicObserver,
    PicoTopicsRunConfig,
    body_bone_segments,
    build_parser,
    hand_bone_segments,
    load_pico_topics_config,
    main,
    ns_to_stamp,
    payload_from_frame,
    pose_to_xyzw,
    resolve_pico_topics_run_config,
    resolve_topic_names,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _pose(position, *, timestamp_ns: int = 1) -> PoseState:
    return PoseState(position, (1.0, 0.0, 0.0, 0.0), timestamp_ns=timestamp_ns)


def test_hand_parent_table_covers_26_joints():
    assert len(HAND_PARENT_INDICES) == len(HAND_JOINT_NAMES)
    assert HAND_PARENT_INDICES[0] == -1
    assert HAND_PARENT_INDICES.count(-1) == 1
    assert all(parent < child for child, parent in enumerate(HAND_PARENT_INDICES) if parent >= 0)


def test_hand_bone_segments_follow_parent_table():
    positions = np.arange(26 * 3, dtype=np.float64).reshape(26, 3)
    segments = hand_bone_segments(positions)
    assert segments.shape == (25, 2, 3)
    np.testing.assert_allclose(segments[0, 0], positions[0])
    np.testing.assert_allclose(segments[0, 1], positions[1])


def test_body_bone_segments_match_24_point_skeleton():
    positions = np.arange(24 * 3, dtype=np.float64).reshape(24, 3)
    segments = body_bone_segments(positions)
    assert segments.shape[1:] == (2, 3)
    assert len(segments) == 23


def test_pose_to_xyzw_reorders_quaternion():
    pose = PoseState((0.1, 0.2, 0.3), (0.0, 1.0, 0.0, 0.0), timestamp_ns=7)
    position, quaternion = pose_to_xyzw(pose)
    assert position == (0.1, 0.2, 0.3)
    np.testing.assert_allclose(quaternion, (1.0, 0.0, 0.0, 0.0))


def test_ns_to_stamp_splits_device_time():
    assert ns_to_stamp(1_500_000_123) == (1, 500_000_123)


def test_payload_from_frame_keeps_raw_hands_and_controllers():
    body = BodyState(tuple(_pose((float(index), 0.0, 1.0), timestamp_ns=11) for index in range(24)), 11)
    left_hand = HandState(
        tuple(_pose((0.01 * index, 0.2, 1.0), timestamp_ns=11) for index in range(26)),
        True,
        11,
    )
    right = ControllerState(
        pose=_pose((0.3, 0.0, 1.1), timestamp_ns=11),
        trigger=0.4,
        grip=0.2,
        axis=(0.1, -0.2),
        primary=True,
    )
    payload = payload_from_frame(
        TeleopFrame(
            timestamp_ns=99,
            body=body,
            controllers={"right": right},
            hands={"left": left_hand},
        )
    )
    assert payload.body_positions is not None
    assert payload.body_timestamp_ns == 11
    assert payload.body_positions.shape == (len(BODY_JOINT_NAMES), 3)
    assert payload.hands["left"] is not None
    assert payload.hands["left"].active
    assert payload.hands["left"].positions.shape == (len(HAND_JOINT_NAMES), 3)
    assert payload.hands.get("right") is None
    assert payload.controllers["right"] is not None
    assert payload.controllers["right"].primary is True
    np.testing.assert_allclose(payload.controllers["right"].position, (0.3, 0.0, 1.1))
    assert "hand_left_poses" in TOPICS


def test_inactive_hand_is_explicit_and_missing_hand_stays_unknown():
    inactive = HandState(
        tuple(_pose((0.0, 0.0, 0.0)) for _ in range(26)),
        False,
        3,
    )
    payload = payload_from_frame(TeleopFrame(timestamp_ns=3, hands={"left": inactive}))
    assert payload.hands["left"] is not None
    assert payload.hands["left"].active is False
    assert payload.hands["left"].positions is None
    assert "right" not in payload.hands


class FakeTopicSdk:
    def __init__(self) -> None:
        self.init_calls = 0
        self.close_calls = 0
        self.frame = 0

    def init(self) -> None:
        self.init_calls += 1

    def close(self) -> None:
        self.close_calls += 1

    def is_body_data_available(self) -> bool:
        return True

    def get_body_timestamp_ns(self) -> int:
        return 2_000_000_000

    def get_body_joints_pose(self) -> list[list[float]]:
        return [[0.01 * joint, 0.0, 0.9, 0.0, 0.0, 0.0, 1.0] for joint in range(24)]

    def get_body_joints_velocity(self) -> list[list[float]]:
        return [[0.0] * 6 for _ in range(24)]

    def get_body_joints_acceleration(self) -> list[list[float]]:
        return [[0.0] * 6 for _ in range(24)]

    def get_body_joints_timestamp(self) -> list[int]:
        return [2_000_000_000] * 24

    def get_time_stamp_ns(self) -> int:
        return 2_000_000_000

    def get_left_hand_is_active(self) -> int:
        return 1

    def get_right_hand_is_active(self) -> int:
        return 0

    def get_left_hand_tracking_state(self) -> list[list[float]]:
        return [[0.01 * joint, 0.15, 1.0, 0.0, 0.0, 0.0, 1.0] for joint in range(26)]

    def get_right_controller_pose(self) -> list[float]:
        return [0.25, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]

    def get_A_button(self) -> bool:
        return True


class FakeBridge:
    def __init__(self) -> None:
        self.opened = False
        self.closed = False
        self.spin_calls = 0
        self.payloads: list[object] = []
        self.component_sets: list[frozenset[str]] = []
        self.latest = None

    def open(self) -> None:
        self.opened = True

    def publish_payload(self, payload, *, components=None) -> None:
        self.payloads.append(payload)
        self.component_sets.append(frozenset(components or ()))
        self.latest = payload

    def spin_once(self, timeout_s: float = 0.0) -> None:
        self.spin_calls += 1

    def snapshot(self):
        return self.latest

    def close(self) -> None:
        self.closed = True


def test_publish_only_loop_emits_hand_payload_without_ros(monkeypatch):
    bridge = FakeBridge()
    code = main(
        ["--publish-only", "--duration", "0.05", "--rate-hz", "100"],
        sdk=FakeTopicSdk(),
        install_signals=False,
        bridge=bridge,
    )
    assert code == 0
    assert bridge.opened and bridge.closed
    assert bridge.spin_calls > 0
    assert bridge.payloads
    assert {
        "body",
        "hands",
        "controllers",
    } <= bridge.component_sets[0]
    first = bridge.payloads[0]
    assert first.hands["left"] is not None
    assert first.hands["left"].positions.shape == (26, 3)
    assert first.controllers["right"] is not None
    assert first.controllers["right"].primary is True


def test_pico_topic_observer_publishes_selected_frames_without_spinning(monkeypatch):
    created = {}

    class FakeBridge:
        def __init__(self, **kwargs):
            created.update(kwargs)
            created["spin_calls"] = 0
            self.payloads = []
            FakeBridge.instance = self

        def open(self) -> None:
            created["opened"] = True

        def publish_payload(self, payload) -> None:
            self.payloads.append(payload)

        def spin_once(self, timeout_s: float = 0.0) -> None:
            created["spin_calls"] += 1

        def close(self) -> None:
            created["closed"] = True

    monkeypatch.setattr("roboparty_teleop.tools.pico_topics.PicoTopicBridge", FakeBridge)
    observer = PicoTopicObserver()
    observer.start()
    joints = tuple(PoseState((0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0), timestamp_ns=3) for _ in range(26))
    observer.on_selected_frame(
        TeleopFrame(timestamp_ns=3, hands={"left": HandState(joints, True, 3)})
    )
    observer.submit("ignored-viser-snapshot")
    observer.close()
    assert created["opened"] is True
    assert created["closed"] is True
    assert created["spin_calls"] == 0
    assert FakeBridge.instance.payloads[0].hands["left"] is not None
    assert FakeBridge.instance.payloads[0].hands["left"].positions.shape == (len(HAND_JOINT_NAMES), 3)


def test_pico_topic_observer_forwards_component_delta(monkeypatch):
    class FakeBridge:
        def __init__(self, **_kwargs):
            self.calls = []
            FakeBridge.instance = self

        def open(self):
            pass

        def publish_payload(self, payload, *, components=None):
            self.calls.append((payload, frozenset(components or ())))

        def close(self):
            pass

    monkeypatch.setattr("roboparty_teleop.tools.pico_topics.PicoTopicBridge", FakeBridge)
    observer = PicoTopicObserver()
    observer.start()
    observer.on_component_frame(
        TeleopFrame(timestamp_ns=3),
        frozenset({"controllers", "controller:right:joy"}),
    )

    assert FakeBridge.instance.calls[0][1] == frozenset(
        {"controllers", "controller:right:joy"}
    )
    observer.close()


def test_pico_topic_observer_legacy_hook_respects_configured_components(
    monkeypatch,
):
    class FakeBridge:
        def __init__(self, **_kwargs):
            self.components = []
            FakeBridge.instance = self

        def open(self):
            pass

        def publish_payload(self, _payload, *, components=None):
            self.components.append(frozenset(components or ()))

        def close(self):
            pass

    monkeypatch.setattr("roboparty_teleop.tools.pico_topics.PicoTopicBridge", FakeBridge)
    observer = PicoTopicObserver(components=("hands",))
    observer.start()
    observer.on_selected_frame(TeleopFrame(timestamp_ns=3))

    assert FakeBridge.instance.components == [frozenset({"hands"})]
    observer.close()


def test_pico_bridge_routes_only_changed_component_tokens():
    from roboparty_teleop.tools.pico_topics import PicoStreamPayload, PicoTopicBridge

    bridge = PicoTopicBridge(publish=True, subscribe=False)
    calls = []
    bridge._publish_body = lambda payload: calls.append("body")
    bridge._publish_hand = lambda payload, side: calls.append(f"hand:{side}")
    bridge._publish_controller_joy = (
        lambda payload, side: calls.append(f"controller:{side}:joy")
    )
    bridge._publish_controller_pose = (
        lambda payload, side: calls.append(f"controller:{side}:pose")
    )
    payload = PicoStreamPayload(timestamp_ns=1)

    bridge.publish_payload(payload, components={"body"})
    bridge.publish_payload(payload, components={"hands", "hand:left"})
    bridge.publish_payload(
        payload, components={"controllers", "controller:right:joy"}
    )

    assert calls == ["body", "hand:left", "controller:right:joy"]


def test_pico_bridge_does_not_publish_unknown_hand_as_inactive(monkeypatch):
    from roboparty_teleop.tools import pico_topics as pico_topics_module
    from roboparty_teleop.tools.pico_topics import (
        HandPayload,
        PicoStreamPayload,
        PicoTopicBridge,
    )

    class Bool:
        data = None

    class Publisher:
        def __init__(self):
            self.messages = []

        def publish(self, message):
            self.messages.append(message)

    bridge = PicoTopicBridge(publish=True, subscribe=False)
    active_publisher = Publisher()
    pose_publisher = Publisher()
    bridge._Bool = Bool
    bridge._PoseArray = object
    bridge._publishers = {
        "hand_left_active": active_publisher,
        "hand_left_poses": pose_publisher,
    }
    monkeypatch.setattr(
        pico_topics_module,
        "_pose_array",
        lambda *_args: object(),
    )

    bridge._publish_hand(PicoStreamPayload(timestamp_ns=1), "left")
    assert active_publisher.messages == []
    assert pose_publisher.messages == []

    bridge._publish_hand(
        PicoStreamPayload(
            timestamp_ns=2,
            hands={"left": HandPayload(active=False, timestamp_ns=2)},
        ),
        "left",
    )
    assert active_publisher.messages[-1].data is False
    assert len(pose_publisher.messages) == 1


def test_hand_subscriber_preserves_active_without_pose():
    from roboparty_teleop.tools.pico_topics import PicoTopicBridge

    bridge = PicoTopicBridge(publish=False, subscribe=True)
    bridge._on_hand_active("left", SimpleNamespace(data=True))
    hand = bridge.snapshot().hands["left"]
    assert hand.active is True
    assert hand.positions is None

    empty_pose = SimpleNamespace(
        header=SimpleNamespace(
            stamp=SimpleNamespace(sec=1, nanosec=2),
        ),
        poses=[],
    )
    bridge._on_hand("left", empty_pose)
    hand = bridge.snapshot().hands["left"]
    assert hand.active is True
    assert hand.positions is None

    bridge._on_hand_active("left", SimpleNamespace(data=False))
    hand = bridge.snapshot().hands["left"]
    assert hand.active is False
    assert hand.positions is None


def test_stale_hand_pose_cannot_reactivate_explicit_inactive_state():
    from roboparty_teleop.tools.pico_topics import PicoTopicBridge

    bridge = PicoTopicBridge(publish=False, subscribe=True)
    bridge._on_hand_active("left", SimpleNamespace(data=False))
    stale_pose = SimpleNamespace(
        header=SimpleNamespace(
            stamp=SimpleNamespace(sec=1, nanosec=2),
        ),
        poses=[
            SimpleNamespace(
                position=SimpleNamespace(x=0.0, y=0.0, z=0.0),
                orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
            )
            for _ in range(len(HAND_JOINT_NAMES))
        ],
    )

    bridge._on_hand("left", stale_pose)

    hand = bridge.snapshot().hands["left"]
    assert hand.active is False
    assert hand.positions is not None


def test_pico_topic_observer_optional_start_failure(monkeypatch):
    class Boom:
        def __init__(self, **kwargs):
            pass

        def open(self) -> None:
            raise RuntimeError("no rclpy")

    monkeypatch.setattr("roboparty_teleop.tools.pico_topics.PicoTopicBridge", Boom)
    observer = PicoTopicObserver(required=False)
    observer.start()
    observer.on_selected_frame(TeleopFrame(timestamp_ns=1))
    observer.raise_if_failed()


def test_conflicting_modes_are_rejected():
    with pytest.raises(ValueError, match="publish-only"):
        main(["--publish-only", "--view-only"], install_signals=False)


def test_teleop_pico_yaml_is_retarget_free_pico_path():
    from roboparty_teleop.config import load_config

    config = load_config(PROJECT_ROOT / "configs/teleop_pico.yaml")
    assert config.retarget is False
    assert config.processors == ()
    assert config.outputs == ()
    assert config.components == ("body", "controllers", "hands")
    assert "robot_config" not in config.visualization
    assert config.visualization["layers"]["pico_body"] is True
    assert config.visualization["layers"]["pico_hands"] is True
    assert config.visualization["layers"]["pico_controllers"] is True
    assert config.visualization["layers"]["scaled_body"] is False
    assert config.visualization["layers"]["robot_reference"] is False
    assert config.pico_topics["enabled"] is True
    assert config.pico_topics["required"] is True
    assert config.pico_topics["topics"] == TOPICS


def test_pico_topics_yaml_publish_only_override(tmp_path):
    path = tmp_path / "pico_topics.yaml"
    path.write_text(
        """
input:
  components: [body, controllers, hands]
pico_topics:
  publish: true
  view: true
  show_body: true
  show_controllers: true
""",
        encoding="utf-8",
    )
    args = build_parser().parse_args(["--config", str(path), "--publish-only"])
    config = resolve_pico_topics_run_config(args)
    assert config.publish is True
    assert config.view is False
    assert config.components == ("body", "controllers", "hands")
    assert config.show_body is True
    assert config.show_controllers is True
    assert dict(config.topics) == TOPICS


def test_pico_topic_names_can_be_overridden():
    resolved = resolve_topic_names({"body_poses": "/custom/body/poses"})
    assert resolved["body_poses"] == "/custom/body/poses"
    assert resolved["hand_left_poses"] == TOPICS["hand_left_poses"]
    with pytest.raises(ValueError, match="absolute"):
        resolve_topic_names({"body_poses": "pico/body/poses"})
    with pytest.raises(ValueError, match="unsupported pico topic"):
        resolve_topic_names({"head": "/pico/head"})
    config = PicoTopicsRunConfig(topics={"hand_left_poses": "/debug/left/hand"})
    assert config.topics["hand_left_poses"] == "/debug/left/hand"
    assert config.topics["body_poses"] == TOPICS["body_poses"]


def test_pico_topics_yaml_can_rename_one_topic(tmp_path):
    path = tmp_path / "pico_topics.yaml"
    path.write_text(
        """
input:
  components: [body, hands]
pico_topics:
  view: false
  topics:
    body_poses: /debug/body/poses
""",
        encoding="utf-8",
    )
    config = load_pico_topics_config(path)
    assert config.topics["body_poses"] == "/debug/body/poses"
    assert config.topics["hand_right_poses"] == TOPICS["hand_right_poses"]
    assert config.view is False
