from __future__ import annotations

import numpy as np

from roboparty_teleop.contract import (
    BODY_JOINT_NAMES,
    HAND_JOINT_NAMES,
    BodyState,
    HandState,
    PoseState,
    TeleopFrame,
)
from roboparty_teleop.processors import LiveBodyAligner, RP1GMRProcessor


DIRECT_GMR_NAMES = {
    "Pelvis", "Spine3", "Left_Hip", "Right_Hip", "Left_Knee", "Right_Knee",
    "Left_Ankle", "Right_Ankle", "Left_Shoulder", "Right_Shoulder",
    "Left_Elbow", "Right_Elbow", "Left_Wrist", "Right_Wrist",
}


def pose_dict(pelvis_x: float = 0.0) -> dict[str, list[list[float]]]:
    result = {}
    for index, name in enumerate(BODY_JOINT_NAMES):
        result[name] = [
            [pelvis_x + index * 0.01, index * 0.02, 0.2 + index * 0.03],
            [1.0, 0.0, 0.0, 0.0],
        ]
    return result


def teleop_frame() -> TeleopFrame:
    poses = pose_dict(2.0)
    body = BodyState(
        tuple(PoseState(tuple(poses[name][0]), tuple(poses[name][1]), timestamp_ns=100) for name in BODY_JOINT_NAMES),
        100,
    )
    return TeleopFrame(timestamp_ns=100, body=body, sequence=1, received_timestamp_ns=110)


def test_live_body_aligner_preserves_xy_yaw_continuity_after_reset():
    aligner = LiveBodyAligner(height_strategy="none")
    first = aligner.process(pose_dict(5.0))
    second = aligner.process(pose_dict(6.0))
    aligner.reset_continuity()
    reconnected = aligner.process(pose_dict(100.0))

    np.testing.assert_allclose(first.poses["Pelvis"][0][:2], [0.0, 0.0])
    np.testing.assert_allclose(second.poses["Pelvis"][0][:2], [1.0, 0.0])
    np.testing.assert_allclose(reconnected.poses["Pelvis"][0][:2], [1.0, 0.0])


def test_live_body_aligner_applies_per_frame_minimum_height():
    poses = pose_dict()
    poses["Left_Foot"][0][2] = -0.2
    result = LiveBodyAligner(
        align_pelvis_xy_yaw=False,
        min_link_height_m=0.01,
        height_strategy="per_frame",
    ).process(poses)

    assert result.height_offset_m == 0.21000000000000002
    assert min(pose[0][2] for pose in result.poses.values()) == 0.010000000000000009


def test_gmr_visualization_metadata_preserves_sparse_direct_layers():
    class Retargeter:
        human_scale_table = {name: 0.8 for name in DIRECT_GMR_NAMES}

        def retarget(self, poses):
            self.received = poses
            self.scaled_human_data = {
                name: [np.asarray(poses[name][0]) * 0.8, np.asarray(poses[name][1])]
                for name in DIRECT_GMR_NAMES
            }
            return np.asarray([0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24)

    def reference_builder(qpos, _frame):
        return {
            "body_position": np.zeros((27, 3)),
            "body_orientation": np.tile([1.0, 0.0, 0.0, 0.0], (27, 1)),
            "metadata": {"body_names": tuple(f"body_{index}" for index in range(27))},
        }

    retargeter = Retargeter()
    result = RP1GMRProcessor(
        retargeter,
        reference_builder=reference_builder,
        capture_visualization=True,
        height_strategy="none",
    ).process(teleop_frame())
    visualization = result.metadata["visualization"]

    assert visualization["schema_version"] == 1
    assert set(visualization) == {
        "schema_version", "frame_id", "position_units", "quaternion_order",
        "normalized_body", "scaled_body", "robot_reference",
    }
    assert visualization["normalized_body"]["body_names"] == BODY_JOINT_NAMES
    assert visualization["normalized_body"]["body_pos_w"][0][0] == 2.0
    assert retargeter.received["Pelvis"][0][0] == 0.0
    scaled = visualization["scaled_body"]
    expected_names = tuple(name for name in BODY_JOINT_NAMES if name in DIRECT_GMR_NAMES)
    assert scaled["body_names"] == expected_names
    assert len(scaled["body_pos_w"]) == len(DIRECT_GMR_NAMES) == 14
    assert scaled["direct_gmr_mask"] == (True,) * 14
    assert scaled["direct_ik_mask"] == scaled["direct_gmr_mask"]
    assert scaled["completion_method"] == ("direct_ik",) * 14
    robot = visualization["robot_reference"]
    assert len(robot["qpos"]) == 31
    assert len(robot["body_names"]) == len(robot["body_pos_w"]) == len(robot["body_quat_w"]) == 27
    snapshot = RP1GMRProcessor(
        retargeter,
        reference_builder=reference_builder,
        capture_visualization=False,
    ).visualization_snapshot(teleop_frame(), result)
    assert snapshot is None

    processor = RP1GMRProcessor(
        Retargeter(),
        reference_builder=reference_builder,
        capture_visualization=True,
        height_strategy="none",
    )
    frame = teleop_frame()
    reference = processor.process(frame)
    snapshot = processor.visualization_snapshot(frame, reference, armed=True)
    assert len(snapshot.normalized_body) == 24
    assert tuple(snapshot.scaled_body) == expected_names
    assert len(snapshot.robot_qpos) == 31
    assert snapshot.armed is True
    assert snapshot.hands == {}

    joints = tuple(
        PoseState((0.01 * index, 0.2, 1.0), (1.0, 0.0, 0.0, 0.0), timestamp_ns=100)
        for index in range(26)
    )
    handed = TeleopFrame(
        timestamp_ns=100,
        body=frame.body,
        hands={
            "left": HandState(joints, True, 100),
            "right": HandState(joints, False, 100),
        },
        sequence=1,
        received_timestamp_ns=110,
    )
    handed_snapshot = processor.visualization_snapshot(handed, reference, armed=True)
    assert set(handed_snapshot.hands["left"]) == set(HAND_JOINT_NAMES)
    assert "right" not in handed_snapshot.hands


def test_gmr_visualization_accepts_pelvis_spine2_without_spine3():
    class Retargeter:
        human_scale_table = {"Pelvis": 0.8, "Spine2": 0.9}

        def retarget(self, poses):
            # Deliberately use non-canonical insertion order. The visualization
            # contract must provide stable Pico body order to its consumer.
            self.scaled_human_data = {
                "Spine2": [np.asarray(poses["Spine2"][0]) * 0.9, poses["Spine2"][1]],
                "Pelvis": [np.asarray(poses["Pelvis"][0]) * 0.8, poses["Pelvis"][1]],
            }
            return np.asarray([0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24)

    def reference_builder(qpos, _frame):
        return {
            "body_position": np.zeros((27, 3)),
            "body_orientation": np.tile([1.0, 0.0, 0.0, 0.0], (27, 1)),
            "metadata": {"body_names": tuple(f"body_{index}" for index in range(27))},
        }

    processor = RP1GMRProcessor(
        Retargeter(),
        reference_builder=reference_builder,
        capture_visualization=True,
        height_strategy="none",
    )
    frame = teleop_frame()
    reference = processor.process(frame)
    visualization = reference.metadata["visualization"]
    scaled = visualization["scaled_body"]

    assert scaled["body_names"] == ("Pelvis", "Spine2")
    assert len(scaled["body_pos_w"]) == len(scaled["body_quat_w"]) == 2
    assert scaled["direct_ik_mask"] == scaled["direct_gmr_mask"] == (True, True)
    assert scaled["completion_method"] == ("direct_ik", "direct_ik")
    assert len(visualization["robot_reference"]["qpos"]) == 31
    assert processor.drain_runtime_errors() == ()

    snapshot = processor.visualization_snapshot(frame, reference)
    assert tuple(snapshot.scaled_body) == ("Pelvis", "Spine2")
    assert len(snapshot.robot_qpos) == 31
    assert len(snapshot.robot_body_names) == 27


def test_robot_reference_visualization_accepts_empty_scaled_body():
    class Retargeter:
        human_scale_table = {}

        def retarget(self, _poses):
            self.scaled_human_data = {}
            return np.asarray([0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24)

    def reference_builder(qpos, _frame):
        return {
            "body_position": np.zeros((27, 3)),
            "body_orientation": np.tile([1.0, 0.0, 0.0, 0.0], (27, 1)),
            "metadata": {"body_names": tuple(f"body_{index}" for index in range(27))},
        }

    processor = RP1GMRProcessor(
        Retargeter(),
        reference_builder=reference_builder,
        capture_visualization=True,
        height_strategy="none",
    )
    frame = teleop_frame()
    reference = processor.process(frame)
    visualization = reference.metadata["visualization"]

    assert visualization["scaled_body"]["body_names"] == ()
    assert visualization["scaled_body"]["direct_ik_mask"] == ()
    assert len(visualization["robot_reference"]["qpos"]) == 31
    assert processor.drain_runtime_errors() == ()

    snapshot = processor.visualization_snapshot(frame, reference)
    assert snapshot.scaled_body == {}
    assert len(snapshot.robot_qpos) == 31


def test_gmr_visualization_keeps_legacy_full_scaled_body():
    class Retargeter:
        human_scale_table = {name: 1.0 for name in BODY_JOINT_NAMES}

        def retarget(self, poses):
            self.scaled_human_data = {
                name: [np.asarray(poses[name][0]), np.asarray(poses[name][1])]
                for name in reversed(BODY_JOINT_NAMES)
            }
            return np.asarray([0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24)

    processor = RP1GMRProcessor(
        Retargeter(), capture_visualization=True, height_strategy="none"
    )
    frame = teleop_frame()
    reference = processor.process(frame)
    scaled = reference.metadata["visualization"]["scaled_body"]

    assert scaled["body_names"] == BODY_JOINT_NAMES
    assert len(scaled["body_pos_w"]) == len(scaled["body_quat_w"]) == 24
    assert scaled["direct_ik_mask"] == scaled["direct_gmr_mask"] == (True,) * 24
    assert scaled["completion_method"] == ("direct_ik",) * 24
    assert tuple(processor.visualization_snapshot(frame, reference).scaled_body) == BODY_JOINT_NAMES
