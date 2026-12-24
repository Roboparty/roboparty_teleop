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


_RELEASES: dict[int, int] = {}


def _release(policy) -> None:
    """What the Supervisor reports after an accepted A."""

    _RELEASES[id(policy)] = abs(_RELEASES.get(id(policy), 0)) + 1


def _block(policy) -> None:
    _RELEASES[id(policy)] = -abs(_RELEASES.get(id(policy), 0))


def _tick(policy, live):
    release = _RELEASES.get(id(policy), 0)
    return policy.tick(live, released=release > 0, release_id=abs(release))


@pytest.fixture(autouse=True)
def _fresh_releases():
    _RELEASES.clear()


def _ankle_pitch_offsets(value: float = 0.05) -> list[float]:
    offsets = [0.0] * 28
    offsets[RP1_28DOF_JOINT_NAMES.index("left_ankle_pitch_joint")] = value
    offsets[RP1_28DOF_JOINT_NAMES.index("right_ankle_pitch_joint")] = value
    return offsets


def test_idle_publishes_stand_pose_until_start():
    policy = _policy()
    payload = _tick(policy, None)
    assert payload["root_position"] == [0.0, 0.0, 0.78]
    assert payload["root_orientation"] == [1.0, 0.0, 0.0, 0.0]
    assert payload["joint_position"] == list(IDLE_JOINTS)
    assert policy.mode == "idle"
    # Live data alone never moves the robot.
    assert _tick(policy, _live())["joint_position"] == list(IDLE_JOINTS)


def test_joint_offsets_apply_when_ingest_live_gmr_not_idle():
    offsets = _ankle_pitch_offsets(0.05)
    policy = _policy(publish_joint_offsets=offsets, transition_steps=0)
    idle = _tick(policy, None)["joint_position"]
    assert idle == list(IDLE_JOINTS)

    live_joints = [0.4] * 28
    _release(policy)
    live = _tick(policy, _live(joints=live_joints))["joint_position"]
    expected_live = list(live_joints)
    expected_live[4] += 0.05
    expected_live[10] += 0.05
    assert live == expected_live


def test_root_height_offset_applies_when_ingest_live_gmr_not_idle():
    policy = _policy(publish_root_height_offset=-0.15, transition_steps=0)
    idle = _tick(policy, None)
    assert idle["root_position"] == [0.0, 0.0, 0.78]

    live = _live(z=0.9)
    _release(policy)
    published = _tick(policy, live)
    assert published["root_position"][2] == pytest.approx(0.75)
    assert published["root_position"][:2] == pytest.approx([0.0, 0.0])


def test_root_pitch_offset_applies_when_ingest_live_gmr_not_idle():
    pitch = -0.05
    policy = _policy(publish_root_pitch_offset=pitch, transition_steps=0)
    baseline = _policy(transition_steps=0)
    idle = _tick(policy, None)
    assert idle["root_orientation"] == [1.0, 0.0, 0.0, 0.0]
    assert idle["root_position"] == [0.0, 0.0, 0.78]
    assert idle["joint_position"] == list(IDLE_JOINTS)

    yaw = math.pi / 2.0
    live = _live()
    live["root_orientation"] = [math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw)]
    _release(baseline)
    aligned = _tick(baseline, live)
    _release(policy)
    published = _tick(policy, live)
    assert published["root_orientation"] == pytest.approx(
        list(apply_local_pitch_wxyz(aligned["root_orientation"], pitch))
    )


def test_release_blends_to_live():
    policy = _policy(transition_steps=2)
    _tick(policy, _live())
    _release(policy)
    first = _tick(policy, _live())
    second = _tick(policy, _live())
    assert first["joint_position"] != list(IDLE_JOINTS)
    assert second["joint_position"] == [0.5] * 28
    assert policy.mode == "live"
    assert policy.following


def test_blocked_returns_to_stand_and_only_a_new_release_follows_again():
    policy = _policy(transition_steps=0)
    _release(policy)
    assert _tick(policy, _live())["joint_position"] == [0.5] * 28
    _block(policy)
    for _ in range(3):
        stopped = _tick(policy, _live())
    assert policy.mode == "idle"
    assert stopped["root_position"][2] == 0.78
    _release(policy)
    assert _tick(policy, _live())["joint_position"] == [0.5] * 28


def test_stop_and_restart_between_two_ticks_blends_instead_of_jumping():
    policy = _policy(transition_steps=10)
    _release(policy)
    for _ in range(10):
        _tick(policy, _live(joints=[0.5] * 28))
    assert policy.mode == "live"
    # The Supervisor stopped and restarted before the next output cycle.
    _release(policy)
    moved = _tick(policy, _live(joints=[1.5] * 28))
    assert policy.mode == "transition"
    assert moved["joint_position"][0] == pytest.approx(0.6)


def test_unusable_live_payload_returns_to_stand_until_a_new_release():
    policy = _policy(transition_steps=0)
    _release(policy)
    _tick(policy, _live())
    _tick(policy, _live(joints=[0.5] * 27))
    for _ in range(3):
        payload = _tick(policy, _live())
    assert payload["joint_position"] == list(IDLE_JOINTS)
    assert not policy.live_requested


def test_hundred_step_blend_reaches_live():
    policy = _policy(transition_steps=100)
    _release(policy)
    last = None
    for _ in range(100):
        last = _tick(policy, _live(joints=[1.0] * 28))
        assert last["root_position"][2] >= 0.78
    assert last["joint_position"] == [1.0] * 28
    assert policy.mode == "live"


def test_yaw_alignment_keeps_live_height():
    yaw = math.pi / 2.0
    live = _live(z=1.1)
    live["root_orientation"] = [math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw)]
    policy = _policy(transition_steps=0)
    _release(policy)
    payload = _tick(policy, live)
    assert payload["root_position"][2] == 1.1


def test_live_root_alignment_preserves_millimeter_xy_motion():
    policy = _policy(transition_steps=0)
    first = _live()

    _release(policy)
    _tick(policy, first)

    moved = _live()
    moved["root_position"][0] += 0.001
    moved["root_position"][1] -= 0.002
    payload = _tick(policy, moved)

    assert payload["root_position"] == pytest.approx(
        [0.001, -0.002, 0.9],
        rel=1e-12,
        abs=1e-12,
    )


def test_services_report_the_supervisor_answer_without_ros():
    refusal = ["No fresh XR/GMR reference frame is available"]
    stops = []
    services = DeployTeleopServices(lambda: refusal[0], lambda: stops.append(1))

    class Response:
        success = False
        message = ""

    failed = services._on_start(None, Response())
    assert failed.success is False
    assert "fresh" in failed.message
    refusal[0] = None
    assert services._on_start(None, Response()).success is True
    assert services._on_stop(None, Response()).success is True
    assert stops == [1]
