"""Read-only point layers and scene placement; never alter selected targets."""

import numpy as np

from ..contracts.frames import BODY_NAMES, PN_BODY_PARENTS


class DiagnosticLayers:
    MODES = {"Overlay": "overlay", "Front / back": "centered", "World": "world"}

    def __init__(self, server, config, refresh):
        self.server = server
        self.points = {}
        self.lines = None
        self.hand_lines = {}
        self.hand_tips = {}
        self.hand_positions = {}
        self._robot_position = np.zeros(3)
        self.human_root = server.scene.add_frame("/human", show_axes=False, visible=False)
        self.scaled_root = server.scene.add_frame("/scaled", show_axes=False, visible=False)
        self.robot_fk_root = server.scene.add_frame("/robot_fk", show_axes=False, visible=False)
        self.human_label = server.scene.add_label("/human/label", "Human input (conditioned)", position=(0, 0, 1.9))
        self.human_marker = server.scene.add_frame("/human/root", show_axes=False)
        server.scene.add_icosphere("/human/root/marker", radius=0.035, color=(40, 145, 235))
        self.human_projection = server.scene.add_line_segments(
            "/human/projection", points=np.zeros((1, 2, 3)), colors=(40, 145, 235),
            thickness=1.5, thickness_units="screen")
        with server.gui.add_folder("Comparison", expand_by_default=True):
            self.mode = server.gui.add_dropdown("Layout", options=tuple(self.MODES),
                initial_value=next(label for label, mode in self.MODES.items() if mode == config.display_mode))
            self.alignment = server.gui.add_dropdown("Pelvis alignment", options=("XY", "XYZ"),
                initial_value=config.overlay_alignment.upper())
            self.spacing = server.gui.add_slider("Spacing (m)", min=0, max=5, step=0.1,
                                                 initial_value=config.comparison_spacing_m)
        with server.gui.add_folder("Layers", expand_by_default=False):
            self.human = server.gui.add_checkbox("Human (blue)", initial_value=config.show_human)
            self.human_hands = server.gui.add_checkbox("Human hand skeleton", initial_value=config.show_human_hands)
            self.scaled = server.gui.add_checkbox("Scaled targets", initial_value=config.show_scaled)
            self.robot_fk = server.gui.add_checkbox("Robot FK", initial_value=config.show_robot_fk)
            self.root_marker = server.gui.add_checkbox("Human root", initial_value=True)
            self.projection = server.gui.add_checkbox("Human ground projection", initial_value=True)
        for handle in (self.human, self.scaled, self.robot_fk, self.mode, self.spacing,
                       self.alignment, self.root_marker, self.projection, self.human_hands):
            handle.on_update(refresh)
        self._controls()

    @property
    def display_mode(self):
        return self.MODES[self.mode.value]

    def _controls(self):
        self.alignment.visible = self.display_mode == "overlay"
        self.spacing.visible = self.display_mode == "centered"

    def robot_position(self, target):
        if self.display_mode != "centered":
            return target.root_position
        # Lanes stay fixed even if input expires or the human layer is hidden.
        return (0, 0, target.root_position[2])

    def _display_points(self, points, anchor_name, name="human", *, reference=None):
        positions = np.asarray(points.positions, dtype=np.float64)
        reference = points if reference is None else reference
        anchor = np.asarray(reference.positions[reference.names.index(anchor_name)], dtype=np.float64)
        if self.display_mode == "centered":
            # Center before Viser quantizes point data, preserving small local motion.
            positions[:, :2] -= anchor[:2]
        elif self.display_mode == "overlay" and name in ("human", "scaled"):
            count = 3 if self.alignment.value == "XYZ" else 2
            positions[:, :count] += self._robot_position[:count] - anchor[:count]
        return positions.astype(np.float32)

    @staticmethod
    def _anchor_name(points, preferred):
        if points is None or not points.names:
            return preferred
        return points.root_name or (preferred if preferred in points.names else points.names[0])

    def _points(self, name, points, color, anchor_name):
        if points is None or not points.positions:
            if name in self.points:
                self.points[name].visible = False
            return
        positions = self._display_points(points, anchor_name, name)
        if name not in self.points:
            self.points[name] = self.server.scene.add_point_cloud(
                f"/{name}/points", points=positions, colors=color, point_size=0.015,
                precision="float32", point_shape="circle")
        else:
            self.points[name].points = positions
            self.points[name].visible = True
        if name == "human":
            by_name = dict(zip(points.names, positions))
            if points.parents:
                edges = ((parent, child) for child, parent in zip(points.names, points.parents)
                         if parent is not None)
            elif set(points.names) == set(BODY_NAMES):
                edges = ((BODY_NAMES[a], BODY_NAMES[b]) for a, b in (
                    (0, 1), (0, 2), (0, 3), (1, 4), (2, 5), (3, 6),
                    (4, 7), (5, 8), (6, 9), (7, 10), (8, 11), (9, 12),
                    (9, 13), (9, 14), (12, 15), (13, 16), (14, 17),
                    (16, 18), (17, 19), (18, 20), (19, 21), (20, 22), (21, 23)))
            else:
                edges = ((parent, child) for child, parent in PN_BODY_PARENTS.items()
                         if parent is not None)
            segments = np.asarray([(by_name[parent], by_name[child]) for parent, child in edges
                                   if parent in by_name and child in by_name], dtype=np.float32).reshape(-1, 2, 3)
            if self.lines is None:
                self.lines = self.server.scene.add_line_segments(
                    "/human/bones", points=segments, colors=color, thickness=4, thickness_units="screen")
            else:
                self.lines.points = segments

    def _hands(self, preview, human_anchor):
        self.hand_positions.clear()
        for side in ("left", "right"):
            points = getattr(preview, side + "_hand")
            visible = bool(self.human_root.visible and self.human_hands.value and points is not None)
            if not visible:
                if side in self.hand_lines:
                    self.hand_lines[side].visible = self.hand_tips[side].visible = False
                continue
            # Both layers use the pelvis translation; centering a hand on its
            # own wrist would detach it from the body in comparison layouts.
            positions = self._display_points(points, human_anchor, reference=preview.human)
            self.hand_positions[side] = positions
            by_name = dict(zip(points.names, positions))
            segments = np.asarray([(by_name[parent], by_name[name]) for name, parent
                                   in zip(points.names, points.parents) if parent is not None],
                                  dtype=np.float32).reshape(-1, 2, 3)
            tips = np.asarray([by_name[name] for name in points.names if name.endswith("Tip")],
                              dtype=np.float32).reshape(-1, 3)
            if side not in self.hand_lines:
                self.hand_lines[side] = self.server.scene.add_line_segments(
                    f"/human/{side}_hand/bones", points=segments, colors=(40, 145, 235),
                    thickness=2, thickness_units="screen")
                self.hand_tips[side] = self.server.scene.add_point_cloud(
                    f"/human/{side}_hand/tips", points=tips, colors=(85, 200, 245),
                    point_size=0.008, precision="float32", point_shape="circle")
            else:
                self.hand_lines[side].points = segments
                self.hand_tips[side].points = tips
                self.hand_lines[side].visible = self.hand_tips[side].visible = True

    def render(self, snapshot):
        self._controls()
        self._robot_position = np.asarray(self.robot_position(snapshot.body))
        preview = snapshot.preview
        self.human_root.position = (self.spacing.value if self.display_mode == "centered" else 0, 0, 0)
        # Optional scaled points overlay the robot lane in centered mode.
        self.scaled_root.position = (0, 0, 0)
        self.robot_fk_root.position = (0, 0, 0)
        self.human_root.visible = self.human.value and preview.human is not None
        self.scaled_root.visible = self.scaled.value and preview.scaled is not None
        self.robot_fk_root.visible = self.robot_fk.value and preview.robot_fk is not None
        human_anchor = self._anchor_name(preview.human, "Pelvis")
        self._points("human", preview.human if self.human.value else None, (40, 145, 235), human_anchor)
        self._points("scaled", preview.scaled if self.scaled.value else None, (240, 150, 35),
                     self._anchor_name(preview.scaled, "Pelvis"))
        self._points("robot_fk", preview.robot_fk if self.robot_fk.value else None,
                     (70, 210, 120), self._anchor_name(preview.robot_fk, "base_link"))
        self._hands(preview, human_anchor)
        if preview.human:
            positions = self._display_points(preview.human, human_anchor)
            pelvis = positions[preview.human.names.index(human_anchor)]
            self.human_label.position = (*pelvis[:2], positions[:, 2].max()+0.15)
            self.human_label.visible = self.display_mode != "overlay"
            self.human_marker.position = pelvis
            self.human_marker.visible = self.root_marker.value
            self.human_projection.points = np.array([[pelvis, (*pelvis[:2], 0)]], dtype=np.float32)
            self.human_projection.visible = self.projection.value

    def visible_points(self):
        for name, root in (("human", self.human_root), ("scaled", self.scaled_root),
                           ("robot_fk", self.robot_fk_root)):
            if root.visible and name in self.points and self.points[name].visible:
                yield self.points[name].points + np.asarray(root.position)
        yield from self.visible_hand_points()

    def visible_hand_points(self, side=None):
        if self.human_root.visible and self.human_hands.value:
            for name, points in self.hand_positions.items():
                if side is None or side == name:
                    yield points + np.asarray(self.human_root.position)
