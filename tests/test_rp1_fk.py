from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from roboparty_teleop.processors.rp1_fk import (
    MuJoCoFKReferenceBuilder,
    RP1_24DOF_JOINT_NAMES,
)


class FakeModel:
    nq = 31
    njnt = 25
    nbody = 3

    def __init__(self, joint_names=RP1_24DOF_JOINT_NAMES):
        self.joint_names = ("root", *joint_names)
        self.body_names = (None, "base_link", "left_foot")
        self.jnt_type = np.asarray([0] + [1] * 24)
        self.jnt_qposadr = np.asarray([0] + list(range(7, 31)))


class FakeData:
    def __init__(self, model):
        self.qpos = np.zeros(model.nq)
        self.xpos = np.zeros((model.nbody, 3))
        self.xquat = np.zeros((model.nbody, 4))


class FakeMujoco:
    mjtJoint = SimpleNamespace(mjJNT_FREE=0)
    mjtObj = SimpleNamespace(mjOBJ_JOINT=1, mjOBJ_BODY=2)

    def __init__(self, model):
        self._model = model
        self.MjModel = SimpleNamespace(from_xml_path=lambda _path: self._model)
        self.MjData = FakeData

    @staticmethod
    def mj_id2name(model, object_type, object_id):
        names = model.joint_names if object_type == 1 else model.body_names
        return names[object_id]

    @staticmethod
    def mj_name2id(model, object_type, name):
        names = model.joint_names if object_type == 1 else model.body_names
        return names.index(name) if name in names else -1

    @staticmethod
    def mj_forward(_model, data):
        data.xpos[1] = data.qpos[:3]
        data.xpos[2] = data.qpos[:3] + 1.0
        data.xquat[1:] = data.qpos[3:7]


def test_fk_builder_validates_and_returns_robot_body_arrays():
    builder = MuJoCoFKReferenceBuilder(
        "/unused/rp1.xml", mujoco_module=FakeMujoco(FakeModel()),
        expected_body_names=("base_link", "left_foot"),
    )
    qpos = np.arange(31, dtype=float)
    result = builder(qpos)

    assert result["body_position"].shape == (2, 3)
    assert result["body_orientation"].shape == (2, 4)
    assert result["metadata"]["body_names"] == ("base_link", "left_foot")
    assert result["metadata"]["joint_names"] == RP1_24DOF_JOINT_NAMES
    np.testing.assert_array_equal(result["metadata"]["qpos"], qpos.astype(np.float32))


def test_fk_builder_rejects_noncanonical_joint_order():
    names = list(RP1_24DOF_JOINT_NAMES)
    names[0], names[1] = names[1], names[0]
    with pytest.raises(ValueError, match="canonical 24-DoF policy order"):
        MuJoCoFKReferenceBuilder(
            "/unused/rp1.xml", mujoco_module=FakeMujoco(FakeModel(tuple(names))),
            expected_body_names=("base_link", "left_foot"),
        )


def test_fk_builder_rejects_wrong_qpos_length():
    builder = MuJoCoFKReferenceBuilder(
        "/unused/rp1.xml", mujoco_module=FakeMujoco(FakeModel()),
        expected_body_names=("base_link", "left_foot"),
    )
    with pytest.raises(ValueError, match="31-value qpos"):
        builder(np.zeros(24))
