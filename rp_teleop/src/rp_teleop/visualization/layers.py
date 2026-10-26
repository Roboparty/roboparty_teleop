"""Read-only point layers and scene placement; never alter selected targets."""

import numpy as np

from ..contracts.frames import BODY_NAMES, PN_BODY_PARENTS


class DiagnosticLayers:
    def __init__(self, server, config, refresh):
        self.server = server
        self.points = {}
        self.lines = None
        self.human_root = server.scene.add_frame("/human", show_axes=False, visible=False)
        self.scaled_root = server.scene.add_frame("/scaled", show_axes=False, visible=False)
        self.robot_fk_root = server.scene.add_frame("/robot_fk", show_axes=False, visible=False)
        self.human_label = server.scene.add_label("/human/label", "Human input", position=(0, 0, 1.9))
        with server.gui.add_folder("Live layers", expand_by_default=True):
            self.human = server.gui.add_checkbox("Human input", initial_value=config.show_human)
            self.scaled = server.gui.add_checkbox("Scaled targets", initial_value=config.show_scaled)
            self.robot_fk = server.gui.add_checkbox("Robot FK", initial_value=config.show_robot_fk)
            self.mode = server.gui.add_dropdown("Coordinates", options=("centered", "world"),
                                                initial_value=config.display_mode)
            self.spacing = server.gui.add_slider("Spacing (m)", min=0, max=5, step=0.1,
                                                 initial_value=config.comparison_spacing_m)
        for handle in (self.human, self.scaled, self.robot_fk, self.mode, self.spacing):
            handle.on_update(refresh)

    def robot_position(self, target):
        if self.mode.value == "world":
            return target.root_position
        # Lanes stay fixed even if input expires or the human layer is hidden.
        return (0, 0, target.root_position[2])

    def _display_points(self, points, anchor_name):
        positions = np.asarray(points.positions, dtype=np.float64)
        if self.mode.value == "centered":
            # Center before Viser quantizes point data, preserving small local motion.
            positions[:, :2] -= positions[points.names.index(anchor_name), :2].copy()
        return positions.astype(np.float32)

    @staticmethod
    def _anchor_name(points, preferred):
        if points is None or not points.names:
            return preferred
        return preferred if preferred in points.names else points.names[0]

    def _points(self, name, points, color, anchor_name):
        if points is None or not points.positions:
            if name in self.points:
                self.points[name].visible = False
            return
        positions = self._display_points(points, anchor_name)
        if name not in self.points:
            self.points[name] = self.server.scene.add_point_cloud(
                f"/{name}/points", points=positions, colors=color, point_size=0.025)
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

    def render(self, snapshot):
        preview = snapshot.preview
        self.human_root.position = (0, self.spacing.value if self.mode.value == "centered" else 0, 0)
        # Optional scaled points overlay the robot lane in centered mode.
        self.scaled_root.position = (0, 0, 0)
        self.robot_fk_root.position = (0, 0, 0)
        self.human_root.visible = self.human.value and preview.human is not None
        self.scaled_root.visible = self.scaled.value and preview.scaled is not None
        self.robot_fk_root.visible = self.robot_fk.value and preview.robot_fk is not None
        human_anchor = self._anchor_name(preview.human, "Pelvis")
        self._points("human", preview.human if self.human.value else None, (225, 85, 135), human_anchor)
        self._points("scaled", preview.scaled if self.scaled.value else None, (230, 175, 30),
                     self._anchor_name(preview.scaled, "Pelvis"))
        self._points("robot_fk", preview.robot_fk if self.robot_fk.value else None,
                     (70, 210, 120), "base_link")
        if preview.human:
            pelvis = self._display_points(preview.human, human_anchor)[preview.human.names.index(human_anchor)]
            self.human_label.position = (*pelvis[:2], max(p[2] for p in preview.human.positions)+0.15)
