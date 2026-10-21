"""Focused stage-one checks: immutable targets, resource/FK mapping, lifecycle."""

from dataclasses import replace
from pathlib import Path
import socket
import time

import numpy as np
import pytest
import trimesh

from rp_teleop import TeleopSession
from rp_teleop.config import PreviewConfig
from rp_teleop.contracts.frames import BODY_NAMES
from rp_teleop.contracts.targets import BodyPoints, BodyTarget, HandTarget, PreviewLayers, TargetSnapshot
from rp_teleop.visualization.model import RobotModel

CONFIG = Path(__file__).resolve().parents[1] / "configs/teleop/preview.yaml"


def test_targets_and_config(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = PreviewConfig.load(CONFIG)
    assert config.body_urdf.is_file()
    values = [0] * 6
    target = HandTarget(values)
    values[0] = 999
    assert target.counts[0] == 0
    with pytest.raises(ValueError):
        HandTarget([0, 0, 0, 0, 0, float("nan")])
    with pytest.raises(ValueError):
        BodyTarget(("a",), (0,), root_wxyz=(0, 0, 0, 0))


def test_meshes_mapping_and_wrist_attachment():
    session = TeleopSession.from_config(CONFIG)
    model = RobotModel(session.config)
    model.update(session.initial_snapshot)
    assert len(model.body.actuated_joint_names) == 28
    for hand in model.hands.values():
        assert len(hand.scene.geometry) == 17
    # Physical assembly: thumbs forward, fingers down, flexion toward the body.
    for side, inward_y in (("left", -1), ("right", 1)):
        hand = model.hands[side]
        base = model.hand_transform(side)
        thumb_side = (hand.get_transform("finger21_link")[:3, 3]
                      - hand.get_transform("finger51_link")[:3, 3])
        assert (base[:3, :3] @ thumb_side)[0] > 0.04
        assert base[2, 2] < -0.9
        tip_open = hand.get_transform("finger22_link")[:3, 3].copy()
        hand.update_cfg(model.hand_angles(side, [0, 0, 1000, 0, 0, 0]))
        curl = base[:3, :3] @ (hand.get_transform("finger22_link")[:3, 3] - tip_open)
        assert inward_y * curl[1] > 0.003
        # The hand base should sit at the centre of the wrist's end face.
        wrist_mesh = trimesh.load_mesh(session.config.body_urdf.parent.parent / "meshes"
                                       / f"{side}_wrist_pitch_link.STL")
        vertices = wrist_mesh.vertices
        face = vertices[np.isclose(vertices[:, 0], vertices[:, 0].max(), atol=1e-6)]
        centre = (face.min(axis=0) + face.max(axis=0)) / 2
        np.testing.assert_allclose(model.mount_transforms[side][:3, 3], centre, atol=1e-4)
    model.update(session.initial_snapshot)
    before = {side: model.hand_transform(side).copy() for side in model.hands}
    opened = model.hands["left"].get_transform("finger22_link").copy()
    snapshot = replace(session.initial_snapshot, left_hand=session.config.hand_presets["grasp"])
    model.update(snapshot)
    assert not np.allclose(opened, model.hands["left"].get_transform("finger22_link"))
    for side in model.hands:
        np.testing.assert_allclose(before[side], model.hand_transform(side))
    angles = list(snapshot.body.positions)
    angles[snapshot.body.joint_names.index("left_elbow_joint")] += 0.3
    model.update(replace(snapshot, body=replace(snapshot.body, positions=angles)))
    assert not np.allclose(before["left"], model.hand_transform("left"))
    np.testing.assert_allclose(before["right"], model.hand_transform("right"))
    expected = model.hand_limits["left"][:, 1]
    np.testing.assert_allclose(list(model.hand_angles("left", [10000] * 6).values()), expected)
    with pytest.raises(ValueError):
        model.hand_angles("right", [10001] * 6)


def test_session_start_stop_and_latest():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = replace(PreviewConfig.load(CONFIG), port=port)
    session = TeleopSession(config)
    for sequence in range(1, 10):
        session.submit(replace(session.initial_snapshot, sequence=sequence))
    with pytest.raises(ValueError):
        session.submit(session.initial_snapshot)
    with session:
        assert session.observer.backend.sequence.value == 9
        assert session.server.get_port() == port
    session.close()
    assert not session.observer._thread.is_alive()
    with pytest.raises(RuntimeError):
        session.submit(replace(session.initial_snapshot, sequence=10))


def diagnostic_snapshot(config, sequence=1):
    positions = ((0, 0, 0.95), (0, .12, .9), (0, -.12, .9), (0, 0, 1.08),
                 (0, .12, .5), (0, -.12, .5), (0, 0, 1.2), (0, .12, .1), (0, -.12, .1),
                 (0, 0, 1.35), (.12, .12, .04), (.12, -.12, .04), (0, 0, 1.5),
                 (0, .1, 1.38), (0, -.1, 1.38), (0, 0, 1.68), (0, .22, 1.4), (0, -.22, 1.4),
                 (0, .4, 1.15), (0, -.4, 1.15), (0, .5, .95), (0, -.5, .95),
                 (0, .52, .85), (0, -.52, .85))
    human = BodyPoints(BODY_NAMES, positions)
    robot_fk = BodyPoints(("base_link", "waist_roll_link"), ((0, 0, 0.95), (0, 0, 1.2)))
    layers = PreviewLayers(human, human, robot_fk)
    return TargetSnapshot(config.stand, config.hand_presets["open"], config.hand_presets["open"],
                          sequence, time.monotonic_ns(), ("follow; E off", "body: live; waiting for A"), layers)


def test_display_centering_preserves_targets_height_rotation_and_world_view():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = replace(PreviewConfig.load(CONFIG), port=port, show_human=True, show_scaled=True,
                     display_mode="centered")
    session = TeleopSession(config)
    snapshot = diagnostic_snapshot(config)
    snapshot = replace(snapshot, body=replace(snapshot.body, root_position=(4, -3, .9),
                                              root_wxyz=(.9, .1, .2, .3)))
    session.submit(snapshot)
    with session:
        viewer = session.observer.backend
        layers = viewer.layers
        assert layers.human_root.visible and layers.scaled_root.visible
        assert layers.robot_fk_root.visible
        assert not hasattr(layers, "candidate_model")
        assert layers.lines.points.shape == (23, 2, 3)
        assert layers.points["robot_fk"].points.shape == (2, 3)
        np.testing.assert_allclose(viewer.root.position, (0, 0, .9))
        np.testing.assert_allclose(viewer.root.wxyz, snapshot.body.root_wxyz)
        human = snapshot.preview.human
        translated = BodyPoints(human.names, tuple((x+10007, y-10005, z+.4) for x, y, z in human.positions))
        changed = replace(snapshot, sequence=2, preview=replace(snapshot.preview, human=translated))
        viewer.render(changed)
        np.testing.assert_allclose(viewer.root.position, (0, 0, .9))
        np.testing.assert_allclose(np.asarray(layers.human_root.position) + layers.points["human"].points[0],
                                   (0, config.comparison_spacing_m, 1.35), atol=1e-3)
        assert layers.points["human"].points[10, 0] == pytest.approx(.12, abs=1e-4)
        # GUI changes redraw the last snapshot without requiring a new input frame.
        layers.mode.value = "world"
        viewer._refresh(None)
        np.testing.assert_allclose(viewer.root.position, (4, -3, .9))
        np.testing.assert_allclose(layers.human_root.position, (0, 0, 0))
        np.testing.assert_allclose(layers.points["robot_fk"].points[0], (0, 0, .95), atol=1e-3)
        assert changed.body == snapshot.body
        assert changed.preview.human == translated
        layers.mode.value = "centered"
        layers.spacing.value = 2
        viewer._refresh(None)
        np.testing.assert_allclose(viewer.root.position, (0, 0, .9))
        assert layers.human_root.position[1] == pytest.approx(2)
        # The final robot stays visible when all diagnostic inputs expire.
        viewer.render(replace(changed, sequence=3, preview=PreviewLayers()))
        assert not layers.human_root.visible and not layers.scaled_root.visible
        assert not layers.robot_fk_root.visible
        assert viewer.root.visible
