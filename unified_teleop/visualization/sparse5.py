"""Local Viser scene for the five RP1 sparse5 position reference points."""

from __future__ import annotations

import sys
from threading import Lock, Thread
from typing import Any

import numpy as np

from ..processors.rp1_fk import RP1_SPARSE5_BODY_NAMES
from ..runtime.latest_frame import LatestFrameBuffer


_MARKERS = {
    "base_link": ("Pelvis", (44, 106, 218)),
    "left_wrist_pitch_link": ("L wrist", (0, 159, 103)),
    "right_wrist_pitch_link": ("R wrist", (183, 65, 171)),
    "left_ankle_roll_link": ("L ankle", (14, 142, 189)),
    "right_ankle_roll_link": ("R ankle", (216, 82, 71)),
}
_POSITION_INDICES = [RP1_SPARSE5_BODY_NAMES.index(name) for name in _MARKERS]


class Sparse5Viewer:
    """Show the five world positions from each six-pose sparse5 reference."""

    def __init__(self, *, port: int = 8081) -> None:
        if not 1 <= port <= 65535:
            raise ValueError("sparse5 viewer port must be between 1 and 65535")
        self._port = port
        self._lock = Lock()
        self._server = None
        self._pending: LatestFrameBuffer[np.ndarray | None] | None = None
        self._thread: Thread | None = None
        self.url: str | None = None

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return

            import viser

            server = viser.ViserServer(host="127.0.0.1", port=self._port, label="RP1 sparse5")
            try:
                server.initial_camera.position = (2.1, -1.25, 1.4)
                server.initial_camera.look_at = (0.0, 0.0, 0.52)
                scene = server.scene
                scene.set_up_direction("+z")
                scene.add_grid(
                    "/world/grid",
                    plane="xy",
                    width=6.0,
                    height=6.0,
                    cell_size=0.25,
                    section_size=1.0,
                )
                scene.add_frame("/world/origin", axes_length=0.18, axes_radius=0.004)
                reference = scene.add_frame("/sparse5", show_axes=False, visible=False)
                points = scene.add_point_cloud(
                    "/sparse5/points",
                    points=np.zeros((len(_MARKERS), 3), dtype=np.float32),
                    colors=np.array([color for _, color in _MARKERS.values()], dtype=np.uint8),
                    point_size=0.045,
                    point_shape="circle",
                    precision="float32",
                )
                labels = tuple(
                    scene.add_label(f"/sparse5/labels/{name}", label, anchor="bottom-center")
                    for name, (label, _) in _MARKERS.items()
                )
                url = f"http://127.0.0.1:{server.get_port()}"
                print(f"RP1 sparse5 viewer: {url}", flush=True)
                pending: LatestFrameBuffer[np.ndarray | None] = LatestFrameBuffer()
                thread = Thread(
                    target=self._render,
                    args=(pending, server, reference, points, labels),
                    name="teleop-sparse5-viewer",
                    daemon=True,
                )
                thread.start()
            except BaseException:
                server.stop()
                raise

            self.url = url
            self._server = server
            self._pending = pending
            self._thread = thread

    def update_pose(self, poses: np.ndarray) -> None:
        if poses.shape != (len(RP1_SPARSE5_BODY_NAMES), 7) or not np.isfinite(poses).all():
            raise ValueError("sparse5 viewer requires six finite xyz + wxyz poses")

        with self._lock:
            if self._pending is not None:
                self._pending.put(poses[_POSITION_INDICES, :3])

    @staticmethod
    def _render(
        pending: LatestFrameBuffer[np.ndarray | None],
        server: Any,
        reference: Any,
        points: Any,
        labels: tuple[Any, ...],
    ) -> None:
        generation = 0
        try:
            while True:
                positions, generation = pending.wait_next(generation)
                if positions is None:
                    return
                with server.atomic():
                    points.points = positions
                    for label, (x, y, z) in zip(labels, positions):
                        label.position = (x, y, z + 0.027)
                    reference.visible = True
        except Exception as exc:
            print(f"RP1 sparse5 viewer stopped rendering: {exc}", file=sys.stderr, flush=True)

    def close(self) -> None:
        with self._lock:
            if self._server is not None:
                try:
                    self._pending.put(None)
                    self._thread.join(timeout=1.0)
                    self._server.stop()
                finally:
                    self._server = self._pending = self._thread = self.url = None
