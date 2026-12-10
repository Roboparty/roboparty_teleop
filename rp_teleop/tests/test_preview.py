"""Focused stage-one checks: immutable targets, resource/FK mapping, lifecycle."""

from dataclasses import replace
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
import socket
import time

import numpy as np
import pytest
import trimesh

from rp_teleop import TeleopSession
from rp_teleop.config import PreviewConfig
from rp_teleop.contracts.frames import BODY_NAMES, PN_BODY_NAMES, PN_BODY_PARENTS
from rp_teleop.contracts.targets import BodyPoints, BodyTarget, HandTarget, PreviewLayers, TargetSnapshot
from rp_teleop.processors.pn_geometry import hand_geometry
from rp_teleop.sources.pnlink import capture_joints
from rp_teleop.visualization.model import RobotModel

CONFIG = Path(__file__).resolve().parents[1] / "configs/teleop/preview.yaml"


@pytest.fixture(scope="module", autouse=True)
def cached_mesh_loading():
    # URDFs and joint state stay independent; only reuse parsed mesh assets.
    cached = lru_cache(maxsize=None)(trimesh.load)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trimesh, "load", lambda *args, **kwargs: cached(*args, **kwargs).copy())
        yield


@pytest.fixture
def preview():
    from rp_teleop.visualization.viser import ViserBackend

    @contextmanager
    def open_preview(config, snapshot):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        viewer = ViserBackend(replace(config, port=port))
        try:
            viewer.render(snapshot)
            yield viewer
        finally:
            viewer.close()

    return open_preview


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
    closed = model.hand_angles("left", [10000] * 6)
    np.testing.assert_allclose([closed[n] for n in session.config.hand_joint_names], expected)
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
        assert session.observer.backend._latest.sequence == 9
        assert session.server.get_port() == port
    session.close()
    assert not session.observer._thread.is_alive()
    with pytest.raises(RuntimeError):
        session.submit(replace(session.initial_snapshot, sequence=10))


def test_body_display_limits_allow_roundoff_without_changing_target():
    session = TeleopSession.from_config(CONFIG)
    model = RobotModel(session.config, load_meshes=False)
    initial = session.initial_snapshot
    name = "left_ankle_pitch_joint"
    index = initial.body.joint_names.index(name)
    for bound, direction in zip(model.body_limits[name], (-1, 1)):
        for value in (np.nextafter(bound, direction*np.inf), bound + direction*5e-7):
            angles = list(initial.body.positions)
            angles[index] = value
            snapshot = replace(initial, body=replace(initial.body, positions=angles))
            body, _ = model.configurations(snapshot)
            assert body[name] == value
            model.update(snapshot)
            assert snapshot.body.positions[index] == value
        angles[index] = bound + direction*1e-4
        with pytest.raises(ValueError, match=name):
            model.configurations(replace(initial, body=replace(initial.body, positions=angles)))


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


def pn_hand_snapshot(config, sequence=1, curl=0.):
    snapshot = diagnostic_snapshot(config, sequence)
    source = snapshot.preview.human.positions
    mapping = (0, 2, 5, 8, 1, 4, 7, 3, 6, 9, 12, 12, 15, 14, 17, 19, 21, 13, 16, 18, 20)
    human = BodyPoints(PN_BODY_NAMES, tuple(source[i] for i in mapping),
                       tuple(PN_BODY_PARENTS[name] for name in PN_BODY_NAMES), "Hips")
    hands = {}
    for side, sign in (("left", 1), ("right", -1)):
        root = side.capitalize() + "Hand"
        joints = {root: {"parent": None, "position": (0, 0, 0), "wxyz": (1, 0, 0, 0)}}
        for i, finger in enumerate(("Thumb", "Index", "Middle", "Ring", "Pinky")):
            parent = root
            if i:
                parent = side.capitalize() + "InHand" + finger
                joints[parent] = {"parent": root, "position": (sign * 3., (2.5-i)*1.8, 0.),
                                  "wxyz": (1, 0, 0, 0)}
            for n in (1, 2, 3):
                name = root + finger + str(n)
                joints[name] = {"parent": parent, "position": (sign * (3. if n == 1 else 2.),
                                                                           4. if i == 0 and n == 1 else 0., 0.),
                                "wxyz": (np.cos(curl/2), 0, -sign*np.sin(curl/2), 0)}
                parent = name
        _, local = hand_geometry(capture_joints(joints, side).pose_map(), side)
        wrist = np.asarray(human.positions[human.names.index(root)])
        rotation = np.array(((0, 0, sign), (0, 1, 0), (-sign, 0, 0)))
        hands[side + "_hand"] = replace(local, positions=tuple(map(tuple,
            np.asarray(local.positions) @ rotation.T + wrist)))
    return replace(snapshot, preview=replace(snapshot.preview, human=human, **hands))


def test_human_hands_stay_attached_in_all_layouts_and_hide_independently(preview):
    config = PreviewConfig.load(CONFIG)
    assert config.show_human_hands
    snapshot = pn_hand_snapshot(config)
    shifted = {name: replace(getattr(snapshot.preview, name), positions=tuple(
        (x+10007, y-10005, z+.4) for x, y, z in getattr(snapshot.preview, name).positions))
        for name in ("human", "left_hand", "right_hand")}
    snapshot = replace(snapshot, preview=replace(snapshot.preview, **shifted))
    with preview(config, snapshot) as viewer:
        layers = viewer.layers
        for layout, alignment in (("叠加对照", "XY"), ("叠加对照", "XYZ"), ("前后对照", "XY"), ("世界位置", "XY")):
            layers.mode.value, layers.alignment.value = layout, alignment
            viewer._refresh(None)
            for side in ("left", "right"):
                wrist_index = snapshot.preview.human.names.index(side.capitalize() + "Hand")
                np.testing.assert_allclose(layers.hand_positions[side][0], layers.points["human"].points[wrist_index])
                assert layers.hand_lines[side].points.shape == (24, 2, 3)
                assert layers.hand_tips[side].points.shape == (5, 3)
                points = viewer._camera_points(side.capitalize() + " hand")
                shown = next(layers.visible_hand_points(side))
                assert np.all(shown.min(axis=0) >= points.min(axis=0))
                assert np.all(shown.max(axis=0) <= points.max(axis=0))
            assert viewer._latest == snapshot
        layers.human_hands.value = False
        viewer._refresh(None)
        assert layers.lines.visible and not layers.hand_lines["left"].visible
        assert not list(layers.visible_hand_points())
        layers.human_hands.value = True
        viewer.render(replace(snapshot, sequence=2, preview=replace(snapshot.preview, left_hand=None)))
        assert not layers.hand_lines["left"].visible and layers.hand_lines["right"].visible
        viewer.render(replace(snapshot, sequence=3))
        assert layers.hand_lines["left"].visible
        layers.human.value = False
        viewer._refresh(None)
        assert not layers.human_root.visible and not list(layers.visible_hand_points())
        assert viewer.root.visible and viewer._latest.body == snapshot.body


def test_display_centering_preserves_targets_height_rotation_and_world_view(preview):
    config = replace(PreviewConfig.load(CONFIG), show_human=True, show_scaled=True, show_robot_fk=True,
                     display_mode="centered")
    snapshot = diagnostic_snapshot(config)
    snapshot = replace(snapshot, body=replace(snapshot.body, root_position=(4, -3, .9),
                                              root_wxyz=(.9, .1, .2, .3)))
    with preview(config, snapshot) as viewer:
        layers = viewer.layers
        assert layers.human_root.visible and layers.scaled_root.visible
        assert layers.robot_fk_root.visible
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
                                   (config.comparison_spacing_m, 0, 1.35), atol=1e-3)
        assert layers.points["human"].points[10, 0] == pytest.approx(.12, abs=1e-4)
        # GUI changes redraw the last snapshot without requiring a new input frame.
        layers.mode.value = "世界位置"
        viewer._refresh(None)
        np.testing.assert_allclose(viewer.root.position, (4, -3, .9))
        np.testing.assert_allclose(layers.human_root.position, (0, 0, 0))
        np.testing.assert_allclose(layers.points["robot_fk"].points[0], (0, 0, .95), atol=1e-3)
        assert changed.body == snapshot.body
        assert changed.preview.human == translated
        layers.mode.value = "前后对照"
        layers.spacing.value = 2
        viewer._refresh(None)
        np.testing.assert_allclose(viewer.root.position, (0, 0, .9))
        np.testing.assert_allclose(layers.human_root.position, (2, 0, 0))
        # The final robot stays visible when all diagnostic inputs expire.
        viewer.render(replace(changed, sequence=3, preview=PreviewLayers()))
        assert not layers.human_root.visible and not layers.scaled_root.visible
        assert not layers.robot_fk_root.visible
        assert viewer.root.visible


def test_overlay_translation_opacity_and_world_pose_are_display_only(preview):
    config = replace(PreviewConfig.load(CONFIG), display_mode="overlay")
    snapshot = diagnostic_snapshot(config)
    snapshot = replace(snapshot, body=replace(snapshot.body, root_position=(4, -3, .8),
                                              root_wxyz=(.9, .1, .2, .3)),
                       status=(*snapshot.status, "recording: saved; pending=-; elapsed=12.0s",
                               "recording path: /robot/raw/session1"))
    with preview(config, snapshot) as viewer:
        layers = viewer.layers
        np.testing.assert_allclose(viewer.root.position, (4, -3, .8))
        np.testing.assert_allclose(layers.points["human"].points[0], (4, -3, .95))
        before = np.array(snapshot.preview.human.positions)
        np.testing.assert_allclose(np.diff(layers.points["human"].points, axis=0),
                                   np.diff(before, axis=0), atol=1e-6)
        assert viewer.origin_label.text == "世界原点"
        assert "4.000 m" in viewer.world_pose.content
        assert "发布已关闭" in viewer.runtime_status.content
        assert "已保存" in viewer.runtime_status.content
        assert "00:12" in viewer.runtime_status.content
        layers.alignment.value = "XYZ"
        viewer.opacity.value = .25
        viewer.left_visible.value = False
        viewer._refresh(None)
        np.testing.assert_allclose(layers.points["human"].points[0], (4, -3, .8))
        np.testing.assert_allclose(np.diff(layers.points["human"].points, axis=0),
                                   np.diff(before, axis=0), atol=1e-6)
        assert all(mesh.opacity == .25 for mesh in viewer.body_view._meshes)
        assert not viewer.hand_views["left"].show_visual
        assert viewer.hand_views["right"].show_visual
        layers.mode.value = "前后对照"
        viewer._refresh(None)
        assert viewer.origin_label.text == "展示原点"
        assert "4.000 m" in viewer.world_pose.content
        assert viewer._latest == snapshot
        np.testing.assert_allclose(viewer.root.wxyz, snapshot.body.root_wxyz)
        np.testing.assert_array_equal(snapshot.preview.human.positions, before)


def test_camera_fits_portrait_landscape_and_preserves_manual_view(monkeypatch, preview):
    config = PreviewConfig.load(CONFIG)
    snapshot = diagnostic_snapshot(config)
    with preview(config, snapshot) as viewer:
        camera = SimpleNamespace(aspect=1.5)
        client = SimpleNamespace(camera=camera, atomic=nullcontext)
        for aspect in (0.46, 1.5):
            camera.aspect = aspect
            for focus in viewer.focus.options:
                viewer.set_camera(client, focus)
                points = viewer._camera_points(focus)
                direction = camera.position - camera.look_at
                direction /= np.linalg.norm(direction)
                right = np.cross(camera.up_direction, direction)
                right /= np.linalg.norm(right)
                up = np.cross(direction, right)
                relative = points - camera.position
                depth = -relative @ direction
                assert np.all(depth > 0)
                assert np.all(np.abs(relative @ right) < depth * np.tan(camera.fov/2) * aspect)
                assert np.all(np.abs(relative @ up) < depth * np.tan(camera.fov/2))
                if aspect < .8:
                    assert np.all((relative @ up) / (depth * np.tan(camera.fov/2)) > .24)
        monkeypatch.setattr(viewer.server, "get_clients", lambda: {1: client})
        camera.position = np.array((8., -9., 10.))
        viewer.render(replace(snapshot, sequence=2))
        np.testing.assert_array_equal(camera.position, (8, -9, 10))
        viewer.layers.mode.value = "世界位置"
        viewer._refresh(None)
        assert not np.array_equal(camera.position, (8, -9, 10))


def test_viser_main_panel_starts_docked_right_and_minimized(preview):
    from viser._messages import GuiSetPanelCollapsedMessage, GuiSetPanelPositionMessage

    config = PreviewConfig.load(CONFIG)
    snapshot = diagnostic_snapshot(config)
    with preview(config, snapshot) as viewer:
        messages = list(viewer.server._websock_server._broadcast_buffer.message_from_id.values())
        positions = [m for m in messages if isinstance(m, GuiSetPanelPositionMessage)]
        collapses = [m for m in messages if isinstance(m, GuiSetPanelCollapsedMessage)]
        assert any(
            m.uuid == "viser-control-panel" and m.position == {"kind": "edge", "edge": "right"}
            for m in positions
        )
        assert any(
            m.uuid == "viser-control-panel" and m.collapsed is True
            for m in collapses
        )
