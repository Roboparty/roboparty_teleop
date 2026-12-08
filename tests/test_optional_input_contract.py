from __future__ import annotations

from roboparty_teleop.acquisition import AcquisitionPlan
from roboparty_teleop.contract import ControllerState, HandState, TeleopFrame
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.runtime import TeleopPipeline
from roboparty_teleop.runtime.component_delta import SourceComponentTracker
from roboparty_teleop.sources import SourceFrame


def _pose(x: float = 0.0) -> list[float]:
    return [x, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _hand(x: float = 0.0) -> list[list[float]]:
    return [_pose(x if index == 0 else 0.0) for index in range(26)]


def test_controller_contract_preserves_missing_and_real_zero_values():
    missing = ControllerState()
    assert missing.pose is None
    assert missing.trigger is None
    assert missing.grip is None
    assert missing.axis is None
    assert missing.axis_click is None
    assert missing.primary is None
    assert missing.secondary is None

    zero = ControllerState(
        trigger=0.0,
        grip=0.0,
        axis=(0.0, 0.0),
        axis_click=False,
        primary=False,
        secondary=False,
    )
    assert zero.trigger == 0.0
    assert zero.grip == 0.0
    assert zero.axis == (0.0, 0.0)
    assert zero.axis_click is False
    assert zero.primary is False
    assert zero.secondary is False


def test_normalizer_omits_empty_controller_but_keeps_explicit_zero_fields():
    frame = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=1,
            controllers={
                "left": {},
                "right": {"trigger": 0.0, "primary_button": False},
            },
        )
    )

    assert "left" not in frame.controllers
    right = frame.controllers["right"]
    assert right.trigger == 0.0
    assert right.primary is False
    assert right.pose is None
    assert right.grip is None
    assert right.axis is None
    assert right.secondary is None
    assert right.axis_click is None


def test_normalizer_preserves_every_explicit_controller_zero_value():
    controller = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=1,
            controllers={
                "right": {
                    "pose": _pose(),
                    "trigger": 0.0,
                    "grip": 0.0,
                    "axis": (0.0, 0.0),
                    "axis_click": False,
                    "primary_button": False,
                    "secondary_button": False,
                }
            },
        )
    ).controllers["right"]

    assert controller.pose is not None
    assert controller.trigger == 0.0
    assert controller.grip == 0.0
    assert controller.axis == (0.0, 0.0)
    assert controller.axis_click is False
    assert controller.primary is False
    assert controller.secondary is False


def test_mapping_constructor_does_not_invent_controller_defaults():
    frame = TeleopFrame.from_mapping(
        {
            "timestamp_ns": 1,
            "controllers": {
                "left": {},
                "right": {"primary": False},
            },
        }
    )

    assert "left" not in frame.controllers
    assert frame.controllers["right"].primary is False
    assert frame.controllers["right"].trigger is None


def test_normalizer_represents_all_four_hand_states():
    frame = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=2,
            hands={
                "left": {},
                "right": {
                    "is_active": False,
                    "tracking_state": _hand(9.0),
                },
            },
        )
    )
    unknown = frame.hands["left"]
    inactive = frame.hands["right"]
    assert unknown.active is None and unknown.joints is None
    assert inactive.active is False and inactive.joints is None

    active_without_pose = XRobotFrameNormalizer().normalize(
        SourceFrame(timestamp_ns=3, hands={"left": {"is_active": True}})
    ).hands["left"]
    assert active_without_pose.active is True
    assert active_without_pose.joints is None
    assert active_without_pose.wrist is None

    full = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=4,
            hands={
                "left": {"is_active": True, "tracking_state": _hand(0.25)}
            },
        )
    ).hands["left"]
    assert full.active is True
    assert full.joints is not None and len(full.joints) == 26
    assert full.wrist is not None


def test_hand_contract_keeps_legacy_positional_construction():
    normalized = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=5,
            hands={
                "left": {"is_active": True, "tracking_state": _hand()}
            },
        )
    )
    joints = normalized.hands["left"].joints
    hand = HandState(joints, True, 5)

    assert hand.active is True
    assert hand.joints == joints


def test_tracker_without_pose_is_omitted_and_derivatives_remain_optional():
    frame = XRobotFrameNormalizer().normalize(
        SourceFrame(
            timestamp_ns=6,
            motion_trackers={
                "missing-pose": {"velocity": [1.0] * 6},
                "pose-only": {"pose": _pose(0.5)},
            },
        )
    )

    assert "missing-pose" not in frame.motion_trackers
    tracker = frame.motion_trackers["pose-only"]
    assert tracker.velocity is None
    assert tracker.acceleration is None


def test_component_tracker_filters_controller_fields_with_acquisition_plan():
    pose_only = AcquisitionPlan.from_input(
        ("controllers",), {"controllers": {}}
    )
    tracker = SourceComponentTracker(
        ("controllers",), acquisition_plan=pose_only
    )
    first = SourceFrame(
        timestamp_ns=1,
        controllers={
            "right": {"pose": _pose(0.0), "primary_button": False}
        },
    )
    tracker.observe(first)

    button_changed = SourceFrame(
        timestamp_ns=2,
        controllers={
            "right": {"pose": _pose(0.0), "primary_button": True}
        },
    )
    assert tracker.observe(button_changed) == frozenset()

    pose_changed = SourceFrame(
        timestamp_ns=3,
        controllers={
            "right": {"pose": _pose(0.1), "primary_button": True}
        },
    )
    assert tracker.observe(pose_changed) == frozenset(
        {"controllers", "controller:right:pose"}
    )

    primary_only = AcquisitionPlan.from_input(
        ("controllers",),
        {"controllers": {"pose": False, "primary": True}},
    )
    tracker = SourceComponentTracker(
        ("controllers",), acquisition_plan=primary_only
    )
    tracker.observe(first)
    primary_pose_changed = SourceFrame(
        timestamp_ns=3,
        controllers={
            "right": {"pose": _pose(0.1), "primary_button": False}
        },
    )
    assert tracker.observe(primary_pose_changed) == frozenset()
    assert tracker.observe(button_changed) == frozenset(
        {"controllers", "controller:right:joy"}
    )


def test_component_tracker_ignores_inactive_hand_pose_cache_with_active_only_plan():
    active_only = AcquisitionPlan.from_input(
        ("hands",), {"hands": {"pose": False, "active": True}}
    )
    tracker = SourceComponentTracker(("hands",), acquisition_plan=active_only)
    tracker.observe(
        SourceFrame(
            timestamp_ns=1,
            hands={
                "left": {"is_active": False, "tracking_state": _hand(0.0)}
            },
        )
    )

    assert tracker.observe(
        SourceFrame(
            timestamp_ns=2,
            hands={
                "left": {"is_active": False, "tracking_state": _hand(0.5)}
            },
        )
    ) == frozenset()


def test_missing_recovery_button_does_not_count_as_release():
    pipeline = TeleopPipeline(None, None, [], [])
    pipeline.handle_tracking_lost()

    unknown = SourceFrame(timestamp_ns=1, controllers={"right": {}})
    pressed = SourceFrame(
        timestamp_ns=2,
        controllers={"right": {"primary_button": True}},
    )
    released = SourceFrame(
        timestamp_ns=3,
        controllers={"right": {"primary_button": False}},
    )

    assert pipeline.handle_recovery_frame(unknown, body_ready=True) is False
    assert pipeline._resume_release_observed is False
    assert pipeline.handle_recovery_frame(pressed, body_ready=True) is False
    assert pipeline.handle_recovery_frame(released, body_ready=True) is False
    assert pipeline.handle_recovery_frame(pressed, body_ready=True) is True
