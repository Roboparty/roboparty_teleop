from __future__ import annotations

import numpy as np
import pytest

from roboparty_teleop.paths import DEFAULT_RP1_28DOF_ROBOT_XML
from roboparty_teleop.processors.rp1_fk import (
    RP1_SPARSE5_BODY_NAMES,
    RP1Sparse5ReferenceBuilder,
)


@pytest.fixture(scope="module")
def builder():
    pytest.importorskip("mujoco")
    return RP1Sparse5ReferenceBuilder(DEFAULT_RP1_28DOF_ROBOT_XML)


def test_sparse5_matches_the_training_body_order_and_world_poses(builder):
    import mujoco

    expected_names = (
        "base_link",
        "waist_yaw_link",
        "left_wrist_pitch_link",
        "right_wrist_pitch_link",
        "left_ankle_roll_link",
        "right_ankle_roll_link",
    )
    assert RP1_SPARSE5_BODY_NAMES == expected_names

    model = mujoco.MjModel.from_xml_path(str(DEFAULT_RP1_28DOF_ROBOT_XML))
    data = mujoco.MjData(model)
    qpos = np.empty(35, dtype=np.float32)
    qpos[:7] = (0.4, -0.7, 1.1, 0.8, -0.2, 0.4, 0.4)
    qpos[7:] = np.linspace(-0.2, 0.3, 28)
    data.qpos[:] = qpos
    mujoco.mj_forward(model, data)

    reference = builder(qpos)

    assert reference.shape == (6, 7)
    assert reference.dtype == np.float32
    np.testing.assert_allclose(reference[0], qpos[:7], atol=1e-6)
    for row, name in zip(reference, expected_names):
        body = data.body(name)
        np.testing.assert_allclose(row[:3], body.xpos, atol=1e-6)
        # q and -q encode the same orientation. Compare components in wxyz order.
        sign = 1.0 if row[3:] @ body.xquat >= 0 else -1.0
        np.testing.assert_allclose(row[3:], sign * body.xquat, atol=1e-6)


@pytest.mark.parametrize("length", [31, 34, 36])
def test_sparse5_rejects_frames_without_35_values(builder, length):
    qpos = np.zeros(length)
    qpos[3] = 1.0

    with pytest.raises(ValueError):
        builder(qpos)


@pytest.mark.parametrize("quat_w", [0.0, 2.0, np.nan, np.inf])
def test_sparse5_rejects_invalid_root_quaternions(builder, quat_w):
    qpos = np.zeros(35)
    qpos[3] = quat_w

    with pytest.raises(ValueError):
        builder(qpos)


def test_sparse5_rejects_nonfinite_joint_positions(builder):
    qpos = np.zeros(35)
    qpos[3] = 1.0
    qpos[-1] = np.nan

    with pytest.raises(ValueError):
        builder(qpos)
