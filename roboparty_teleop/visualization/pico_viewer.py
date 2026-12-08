"""In-process Pico viser backend. No MJCF and no DDS subscription."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import PicoVisualizationConfig, VisualizationLayers
from .health import GMRHealthSnapshot
from .keyboard_gui import attach_keyboard_gui
from .pico_hand_style import (
    PICO_BODY_COLOR,
    PICO_CONTROLLER_COLORS,
    PICO_HAND_SIDE_COLORS,
    body_bone_segments,
    body_positions,
    hand_bone_segments,
    hands_to_draw,
    has_full_pico_body,
    solid_point_colors,
    solid_segment_colors,
)
from .snapshot import VisualizationSnapshot


class PicoViserBackend:
    """Draw raw Pico body, hands, controllers, and optional scaled points."""

    def __init__(
        self,
        config: PicoVisualizationConfig | Any,
        *,
        keyboard: Any | None = None,
    ) -> None:
        try:
            import viser
        except ImportError as exc:
            raise ImportError("Pico visualization requires the optional viser package") from exc
        self.config = config
        layers = getattr(config, "layers", None) or VisualizationLayers(
            normalized_body=True,
            scaled_body=False,
            robot_reference=False,
            pico_hands=True,
            pico_controllers=True,
        )
        self.layers = layers
        name = getattr(config, "name", "pico")
        port = getattr(config, "port", None)
        server_options = {"label": f"roboparty-teleop-{name}"}
        if port is not None:
            server_options["port"] = int(port)
        self.server = viser.ViserServer(**server_options)
        self.server.scene.add_grid(
            "/world/grid",
            plane="xy",
            position=(0.0, 0.0, 0.0),
            width=6.0,
            height=6.0,
            cell_size=0.25,
            section_size=1.0,
        )
        self.server.scene.add_frame(
            "/world/origin",
            show_axes=True,
            axes_length=0.25,
            axes_radius=0.008,
            origin_radius=0.012,
            position=(0.0, 0.0, 0.0),
        )
        self._status = self.server.gui.add_markdown(
            "**Pipeline:** waiting for the first PICO frame"
        )
        self._details = self.server.gui.add_markdown("**Latest Pico frame:** waiting")
        attach_keyboard_gui(self.server.gui, keyboard)
        self._point_handles: dict[str, Any] = {}
        self._line_handles: dict[str, Any] = {}
        self._frame_handles: dict[str, Any] = {}

    def render(self, snapshot: VisualizationSnapshot) -> None:
        self._render_body(
            "normalized",
            snapshot.normalized_body if self.layers.normalized_body else {},
            PICO_BODY_COLOR,
        )
        self._render_points(
            "scaled",
            snapshot.scaled_body if self.layers.scaled_body else {},
            (40, 190, 220),
        )
        self._render_hands(snapshot)
        self._render_controllers(snapshot)
        left = snapshot.hands.get("left") if self.layers.pico_hands else None
        right = snapshot.hands.get("right") if self.layers.pico_hands else None
        self._details.content = (
            f"**Latest Pico frame**  \n"
            f"sequence: `{snapshot.sequence_id}`  \n"
            f"source timestamp: `{snapshot.source_timestamp_ns}`  \n"
            f"body/scaled: `{len(snapshot.normalized_body)}/{len(snapshot.scaled_body)}`  \n"
            f"hands: `left {'ACTIVE' if left else 'inactive'} / "
            f"right {'ACTIVE' if right else 'inactive'}`  \n"
            f"controllers: `{', '.join(snapshot.controllers) or 'none'}`"
        )

    def _render_body(self, key: str, poses: Any, color: tuple[int, int, int]) -> None:
        positions = body_positions(poses)
        if positions is None:
            self._hide(key)
            return
        self._upsert_points(key, f"/human/{key}/points", positions, color, point_size=0.016)
        if has_full_pico_body(poses):
            self._upsert_lines(key, f"/human/{key}/bones", body_bone_segments(positions), color)
        else:
            line = self._line_handles.get(key)
            if line is not None:
                line.visible = False

    def _render_points(self, key: str, poses: Any, color: tuple[int, int, int]) -> None:
        handle = self._point_handles.get(key)
        if not poses:
            if handle is not None:
                handle.visible = False
            return
        points = np.asarray([pose[0] for pose in poses.values()], dtype=np.float32)
        colors = solid_point_colors(color, len(points))
        if handle is None:
            self._point_handles[key] = self.server.scene.add_point_cloud(
                f"/human/{key}", points=points, colors=colors, point_size=0.018
            )
            return
        handle.points = points
        handle.colors = colors
        handle.visible = True

    def _render_hands(self, snapshot: VisualizationSnapshot) -> None:
        drawn = hands_to_draw(snapshot.hands, enabled=self.layers.pico_hands)
        for side in ("left", "right"):
            key = f"hand_{side}"
            positions = drawn[side]
            if positions is None:
                self._hide(key)
                continue
            color = PICO_HAND_SIDE_COLORS[side]
            self._upsert_points(
                key,
                f"/human/pico_hands/{side}/points",
                positions,
                color,
                point_size=0.012,
            )
            self._upsert_lines(
                key,
                f"/human/pico_hands/{side}/bones",
                hand_bone_segments(positions),
                color,
            )

    def _render_controllers(self, snapshot: VisualizationSnapshot) -> None:
        if not self.layers.pico_controllers:
            for side in ("left", "right"):
                handle = self._frame_handles.get(side)
                if handle is not None:
                    handle.visible = False
            return
        for side, color in PICO_CONTROLLER_COLORS.items():
            pose = snapshot.controllers.get(side)
            handle = self._frame_handles.get(side)
            if pose is None:
                if handle is not None:
                    handle.visible = False
                continue
            position, quaternion = pose
            if handle is None:
                self._frame_handles[side] = self.server.scene.add_frame(
                    f"/controller/{side}",
                    show_axes=True,
                    axes_length=0.08,
                    axes_radius=0.005,
                    origin_radius=0.01,
                    origin_color=color,
                    position=position,
                    wxyz=quaternion,
                )
                continue
            handle.position = position
            handle.wxyz = quaternion
            handle.visible = True

    def _upsert_points(
        self,
        key: str,
        path: str,
        positions: np.ndarray,
        color: tuple[int, int, int],
        *,
        point_size: float,
    ) -> None:
        colors = solid_point_colors(color, len(positions))
        handle = self._point_handles.get(key)
        if handle is None:
            self._point_handles[key] = self.server.scene.add_point_cloud(
                path, points=positions, colors=colors, point_size=point_size
            )
            return
        handle.points = positions
        handle.colors = colors
        handle.visible = True

    def _upsert_lines(
        self,
        key: str,
        path: str,
        segments: np.ndarray,
        color: tuple[int, int, int],
    ) -> None:
        if segments.size == 0:
            line = self._line_handles.get(key)
            if line is not None:
                line.visible = False
            return
        colors = solid_segment_colors(color, len(segments))
        line = self._line_handles.get(key)
        if line is None:
            self._line_handles[key] = self.server.scene.add_line_segments(
                path, points=segments, colors=colors, line_width=2.5
            )
            return
        line.points = segments
        line.colors = colors
        line.visible = True

    def _hide(self, key: str) -> None:
        points = self._point_handles.get(key)
        if points is not None:
            points.visible = False
        line = self._line_handles.get(key)
        if line is not None:
            line.visible = False

    def set_health(self, health: GMRHealthSnapshot) -> None:
        return None

    def set_status(self, message: str) -> None:
        from html import escape

        self._status.content = f"**Pipeline:** {escape(message)}"

    def set_supervisor_status(self, message: str, *, color: str) -> None:
        return None

    def close(self) -> None:
        stopper = getattr(self.server, "stop", None)
        if stopper is not None:
            stopper()
