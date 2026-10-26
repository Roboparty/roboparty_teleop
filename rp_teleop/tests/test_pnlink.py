from types import SimpleNamespace

import numpy as np

from rp_teleop.contracts.frames import HAND_POINTS_SIZE, PN_BODY_NAMES, SourceFrame
from rp_teleop.live_config import LiveConfig
from rp_teleop.processors.human import HumanPreprocessor
from rp_teleop.processors.pn_body import PNBodyAdapter
from rp_teleop.sources.pnlink import (PNAdapter, PNLinkProvider, body_source_values,
                                       hand_points, native_pose_to_canonical)


CONFIG = "configs/teleop/pn_demo.yaml"


def body_world():
    return {name: ([0.0, 0.0, 1.0 + index * 0.01], [1.0, 0.0, 0.0, 0.0])
            for index, name in enumerate(PN_BODY_NAMES)}


def hand_joints(side="left"):
    prefix = side.capitalize()
    root = prefix + "Hand"
    result = {root: SimpleNamespace(parent=None, position=np.zeros(3),
                                    wxyz=np.array([1., 0., 0., 0.]))}
    for finger_index, finger in enumerate(("Thumb", "Index", "Middle", "Ring", "Pinky")):
        parent = root
        if finger != "Thumb":
            name = prefix + "InHand" + finger
            result[name] = SimpleNamespace(parent=parent, position=np.array([1., finger_index, 0.]),
                                           wxyz=np.array([1., 0., 0., 0.]))
            parent = name
        for number in (1, 2, 3):
            name = root + finger + str(number)
            result[name] = SimpleNamespace(parent=parent, position=np.array([2., 0., 0.]),
                                           wxyz=np.array([1., 0., 0., 0.]))
            parent = name
    return result


def test_native_pn_axes_and_hand_fk_contract():
    position, quaternion = native_pose_to_canonical((1., 2., 3.), (1., 0., 0., 0.))
    np.testing.assert_allclose(position, (0.03, 0.01, 0.02))
    np.testing.assert_allclose(quaternion, (1., 0., 0., 0.))
    points = hand_points(hand_joints(), "left", {"position_scale": 0.01})
    assert len(points) == HAND_POINTS_SIZE
    assert points[:3] == (0.0, 0.0, 0.0)
    translated = hand_joints()
    translated["LeftHand"].position = np.asarray((5., 6., 7.))
    assert hand_points(translated, "left", {"position_scale": 0.01})[:3] == (0.0, 0.0, 0.0)


def test_pn_hand_basis_can_be_selected_per_side():
    options = {"position_scale": 0.01,
               "basis": {"left": np.eye(3).tolist(),
                         "right": np.diag((-1., 1., 1.)).tolist()}}
    left = hand_points(hand_joints("left"), "left", options)
    right = hand_points(hand_joints("right"), "right", options)
    assert np.isfinite(left).all()
    assert np.isfinite(right).all()
    assert left != right


def test_pn_body_preserves_topology_and_preprocessor_root():
    config = LiveConfig.load(CONFIG)
    values = body_source_values(body_world())
    prepared = HumanPreprocessor(config.gmr, source_kind="pn").process(
        SourceFrame("body", 1, 1, 1, 1, values))
    assert prepared.source_kind == "pn"
    assert prepared.root_name == "Hips"
    assert prepared.points.names == PN_BODY_NAMES
    assert prepared.points.parents[0] is None


def test_pn_body_adapter_keeps_pn_tasks_and_applies_root_scale():
    config = LiveConfig.load(CONFIG)
    values = body_source_values(body_world())
    prepared = HumanPreprocessor(config.gmr, source_kind="pn").process(
        SourceFrame("body", 1, 1, 1, 1, values))
    adapter = PNBodyAdapter(config.pn["calibration"])
    poses = adapter.poses(prepared)
    assert set(poses).issubset(set(PN_BODY_NAMES))
    assert "Hips" in poses
    reference = adapter.source_root_reference
    expected = reference + adapter.scale * (np.asarray(prepared.points.positions[0]) - reference)
    np.testing.assert_allclose(poses["Hips"][0], expected)


def test_pn_sdk_flat_joint_list_gets_contract_parent_links():
    class Joint:
        def __init__(self, name):
            self.name = name
        def get_name(self):
            return self.name
        def get_local_position(self):
            return (1., 2., 3.)
        def get_default_local_position(self):
            return (1., 2., 3.)
        def get_local_rotation(self):
            return (1., 0., 0., 0.)

    class Avatar:
        def get_joints(self):
            return [Joint("Hips"), Joint("Spine"), Joint("LeftHand"),
                    Joint("LeftHandIndex1")]

    records = PNLinkProvider._flat_joints(Avatar())
    assert records["Hips"]["parent"] is None
    assert records["Spine"]["parent"] == "Hips"
    assert records["LeftHandIndex1"]["parent"] == "LeftInHandIndex"


def test_pn_adapter_generation_invalidates_all_channels():
    # Keep the mailbox fake explicit so each channel records independent frames.
    records = {name: [] for name in ("body", "left", "right")}
    boxes = {name: SimpleNamespace(put=records[name].append) for name in records}
    config = SimpleNamespace(pn={"body": {}, "hands": {}})
    adapter = PNAdapter(boxes, config)
    adapter.handle({"generation": 4, "timestamp_ns": 1, "body": body_world(), "hands": {}}, now_ns=10)
    first = {name: records[name][-1] for name in records}
    assert first["body"].generation == 1
    assert first["left"].generation == first["right"].generation == 1
    adapter.handle({"generation": 5, "timestamp_ns": 2, "body": body_world(), "hands": {}}, now_ns=20)
    assert records["body"][-1].generation == 2
    assert records["left"][-1].generation == records["right"][-1].generation == 2
    assert records["body"][-1].sequence > first["body"].sequence
    assert records["left"][-1].valid is False


def test_pn_hands_recover_independently():
    records = {name: [] for name in ("body", "left", "right")}
    boxes = {name: SimpleNamespace(put=records[name].append) for name in records}
    config = SimpleNamespace(pn={"body": {}, "hands": {"position_scale": 0.01}})
    adapter = PNAdapter(boxes, config)
    adapter.handle({"generation": 1, "timestamp_ns": 1,
                    "body": body_world(), "hands": {"left": hand_joints("left")}}, now_ns=10)
    assert records["left"][-1].valid is True
    assert records["right"][-1].valid is False
    left_generation = records["left"][-1].generation
    adapter.handle({"generation": 1, "timestamp_ns": 2,
                    "body": body_world(), "hands": {"right": hand_joints("right")}}, now_ns=20)
    assert records["left"][-1].valid is False
    assert records["left"][-1].generation > left_generation
    assert records["right"][-1].valid is True
