from __future__ import annotations

import math

import pytest

from roboparty_teleop.deploy import DeployReferencePolicy, DeployTeleopServices
from roboparty_teleop.deploy.frames import apply_local_pitch_wxyz
from roboparty_teleop.processors.rp1_fk import RP1_28DOF_JOINT_NAMES


IDLE_JOINTS = (
    -0.1, 0.0, 0.0, -0.3, -0.2, 0.0,
    0.1, 0.0, 0.0, 0.3, -0.2, 0.0,
    0.0, 0.0,
    0.2, 0.2, 0.0, -1.2, 0.0, 0.0, 0.0,
    -0.2, -0.2, 0.0, 1.2, 0.0, 0.0, 0.0,
)


def _policy(**overrides) -> DeployReferencePolicy:
    values = dict(
        processor="rp1_gmr",
        idle_root_position=(0.0, 0.0, 0.78),
        idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
        idle_joint_position=IDLE_JOINTS,
        transition_steps=2,
        source_timeout_ms=1000.0,
    )
    values.update(overrides)
    return DeployReferencePolicy(**values)


def _live(*, z: float = 0.9, joints=None) -> dict:
    return {
        "processor": "rp1_gmr",
        "root_position": [0.1, 0.2, z],
        "root_orientation": [1.0, 0.0, 0.0, 0.0],
        "joint_position": list(joints if joints is not None else [0.5] * 28),
    }


def _ankle_pitch_offsets(value: float = 0.05) -> list[float]:
    offsets = [0.0] * 28
    offsets[RP1_28DOF_JOINT_NAMES.index("left_ankle_pitch_joint")] = value
    offsets[RP1_28DOF_JOINT_NAMES.index("right_ankle_pitch_joint")] = value
    return offsets


def test_idle_publishes_stand_pose_until_start():
    policy = _policy()
    payload = policy.tick(None, None)
    assert payload["root_position"] == [0.0, 0.0, 0.78]
    assert payload["root_orientation"] == [1.0, 0.0, 0.0, 0.0]
    assert payload["joint_position"] == list(IDLE_JOINTS)
    assert policy.mode == "idle"
    assert policy.request_start() == "No fresh XR/GMR reference frame is available"
    assert policy.tick(None, None)["joint_position"] == list(IDLE_JOINTS)


def test_joint_offsets_apply_when_ingest_live_gmr_not_idle():
    offsets = _ankle_pitch_offsets(0.05)
    policy = _policy(publish_joint_offsets=offsets, transition_steps=0)
    idle = policy.tick(None, None)["joint_position"]
    assert idle == list(IDLE_JOINTS)

    live_joints = [0.4] * 28
    policy.tick(_live(joints=live_joints), 0.0)
    policy.request_start()
    live = policy.tick(_live(joints=live_joints), 0.0)["joint_position"]
    expected_live = list(live_joints)
    expected_live[4] += 0.05
    expected_live[10] += 0.05
    assert live == expected_live


def test_root_height_offset_applies_when_ingest_live_gmr_not_idle():
    policy = _policy(publish_root_height_offset=-0.15, transition_steps=0)
    idle = policy.tick(None, None)
    assert idle["root_position"] == [0.0, 0.0, 0.78]

    live = _live(z=0.9)
    policy.tick(live, 0.0)
    policy.request_start()
    published = policy.tick(live, 0.0)
    assert published["root_position"][2] == pytest.approx(0.75)
    assert published["root_position"][:2] == pytest.approx([0.0, 0.0])


def test_root_pitch_offset_applies_when_ingest_live_gmr_not_idle():
    pitch = -0.05
    policy = _policy(publish_root_pitch_offset=pitch, transition_steps=0)
    baseline = _policy(transition_steps=0)
    idle = policy.tick(None, None)
    assert idle["root_orientation"] == [1.0, 0.0, 0.0, 0.0]
    assert idle["root_position"] == [0.0, 0.0, 0.78]
    assert idle["joint_position"] == list(IDLE_JOINTS)

    yaw = math.pi / 2.0
    live = _live()
    live["root_orientation"] = [math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw)]
    baseline.tick(live, 0.0)
    baseline.request_start()
    aligned = baseline.tick(live, 0.0)
    policy.tick(live, 0.0)
    policy.request_start()
    published = policy.tick(live, 0.0)
    assert published["root_orientation"] == pytest.approx(
        list(apply_local_pitch_wxyz(aligned["root_orientation"], pitch))
    )


def test_start_requires_fresh_frame_then_blends():
    policy = _policy(transition_steps=2)
    policy.tick(_live(), 0.0)
    assert policy.request_start() is None
    first = policy.tick(_live(), 0.0)
    second = policy.tick(_live(), 0.0)
    assert first["joint_position"] != list(IDLE_JOINTS)
    assert second["joint_position"] == [0.5] * 28
    assert policy.mode == "live"
    assert policy.following


def test_button_start_waits_for_fresh_frame():
    policy = _policy(transition_steps=0)
    policy.observe_buttons(right_primary=False, left_primary=False)
    policy.observe_buttons(right_primary=True, left_primary=False)
    idle = policy.tick(None, None)
    assert idle["joint_position"] == list(IDLE_JOINTS)
    live = policy.tick(_live(joints=[0.4] * 28), 0.0)
    assert live["joint_position"] == [0.4] * 28
    assert policy.following


def test_left_primary_and_timeout_return_to_idle():
    policy = _policy(transition_steps=0, source_timeout_ms=1000.0)
    policy.tick(_live(), 0.0)
    policy.request_start()
    assert policy.tick(_live(), 0.0)["joint_position"] == [0.5] * 28
    policy.observe_buttons(right_primary=False, left_primary=False)
    policy.observe_buttons(right_primary=False, left_primary=True)
    stopped = policy.tick(_live(), 0.0)
    assert policy.mode == "idle"
    assert stopped["root_position"][2] == 0.78

    policy = _policy(transition_steps=0, source_timeout_ms=1000.0)
    policy.tick(_live(), 0.0)
    policy.request_start()
    policy.tick(_live(), 0.0)
    still_live = policy.tick(_live(), 999.0)
    assert still_live["joint_position"] == [0.5] * 28
    timed_out = policy.tick(_live(), 1000.0)
    assert timed_out["root_position"][2] == 0.78
    assert policy.mode == "idle"


def test_hundred_step_blend_reaches_live():
    policy = _policy(transition_steps=100)
    policy.tick(_live(joints=[1.0] * 28), 0.0)
    assert policy.request_start() is None
    last = None
    for _ in range(100):
        last = policy.tick(_live(joints=[1.0] * 28), 0.0)
        assert last["root_position"][2] >= 0.78
    assert last["joint_position"] == [1.0] * 28
    assert policy.mode == "live"


def test_yaw_alignment_keeps_live_height():
    yaw = math.pi / 2.0
    live = _live(z=1.1)
    live["root_orientation"] = [math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw)]
    policy = _policy(transition_steps=0)
    policy.tick(live, 0.0)
    policy.request_start()
    payload = policy.tick(live, 0.0)
    assert payload["root_position"][2] == 1.1


def test_live_root_alignment_preserves_millimeter_xy_motion():
    policy = _policy(transition_steps=0)
    first = _live()

    policy.tick(first, 0.0)
    assert policy.request_start() is None
    policy.tick(first, 0.0)

    moved = _live()
    moved["root_position"][0] += 0.001
    moved["root_position"][1] -= 0.002
    payload = policy.tick(moved, 0.0)

    assert payload["root_position"] == pytest.approx(
        [0.001, -0.002, 0.9],
        rel=1e-12,
        abs=1e-12,
    )


def test_services_call_policy_without_ros():
    policy = _policy(transition_steps=0)
    services = DeployTeleopServices(policy)

    class Response:
        success = False
        message = ""

    failed = services._on_start(None, Response())
    assert failed.success is False
    assert "fresh" in failed.message
    policy.tick(_live(), 0.0)
    started = services._on_start(None, Response())
    assert started.success is True
    stopped = services._on_stop(None, Response())
    assert stopped.success is True
    assert policy.mode in {"idle", "transition"}
