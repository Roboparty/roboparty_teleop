import numpy as np

from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.processors.pico_motion import (
    CANONICAL_JOINT_ORDER,
    CANONICAL_TO_PICO,
    PICO_TO_CANONICAL,
    canonical_pose_arrays,
    canonical_scaled_to_pico,
    pico_pose_arrays,
    wxyz_to_xyzw,
    xyzw_to_wxyz,
)


def _body_poses() -> dict[str, list[list[float]]]:
    poses = {}
    for index, name in enumerate(BODY_JOINT_NAMES):
        poses[name] = [
            [float(index), float(index + 1), float(index + 2)],
            [0.0, 1.0, 0.0, 0.0],
        ]
    return poses


def test_pico_to_canonical_uses_upper_arm_not_collar():
    assert PICO_TO_CANONICAL["Left_Shoulder"] == "left_shoulder"
    assert PICO_TO_CANONICAL["Pelvis"] == "hips"
    assert PICO_TO_CANONICAL["Spine1"] == "spine"
    assert PICO_TO_CANONICAL["Spine3"] == "chest"
    assert "Left_Collar" not in PICO_TO_CANONICAL
    assert CANONICAL_TO_PICO["left_shoulder"] == "Left_Shoulder"


def test_quaternion_storage_converts_wxyz_and_xyzw():
    wxyz = np.asarray([0.5, 0.5, 0.5, 0.5])
    xyzw = wxyz_to_xyzw(wxyz)
    np.testing.assert_allclose(xyzw, [0.5, 0.5, 0.5, 0.5])
    np.testing.assert_allclose(xyzw_to_wxyz([1.0, 0.0, 0.0, 0.0]), [0.0, 1.0, 0.0, 0.0])


def test_canonical_pose_arrays_are_metres_z_up_xyzw():
    poses = _body_poses()
    names, positions, quaternions_xyzw, parents = canonical_pose_arrays(poses)
    assert names == list(CANONICAL_JOINT_ORDER)
    hips = BODY_JOINT_NAMES.index("Pelvis")
    np.testing.assert_allclose(positions[0], poses["Pelvis"][0])
    np.testing.assert_allclose(quaternions_xyzw[0], wxyz_to_xyzw(poses["Pelvis"][1]))
    assert parents[0] == -1
    assert parents[names.index("chest")] == names.index("spine")
    pico_positions, pico_quats = pico_pose_arrays(poses)
    np.testing.assert_allclose(pico_positions[hips], poses["Pelvis"][0])
    np.testing.assert_allclose(pico_quats[hips], poses["Pelvis"][1])


def test_canonical_scaled_maps_back_to_pico_wxyz():
    names = ("hips", "chest", "left_shoulder")
    transforms = np.asarray(
        [
            [0.1, 0.2, 0.3, 0.0, 0.0, 0.0, 1.0],
            [1.0, 2.0, 3.0, 1.0, 0.0, 0.0, 0.0],
            [4.0, 5.0, 6.0, 0.0, 1.0, 0.0, 0.0],
        ]
    )
    mapped = canonical_scaled_to_pico(names, transforms)
    np.testing.assert_allclose(mapped["Pelvis"][0], [0.1, 0.2, 0.3])
    np.testing.assert_allclose(mapped["Pelvis"][1], [1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(mapped["Spine3"][0], [1.0, 2.0, 3.0])
    np.testing.assert_allclose(mapped["Left_Shoulder"][1], [0.0, 0.0, 1.0, 0.0])
