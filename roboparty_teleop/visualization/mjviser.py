"""Latest-only asynchronous mjviser observer with lazy optional imports."""

from __future__ import annotations

import threading
import time
import sys
from html import escape
from typing import Any, Callable, Protocol

import numpy as np

from .config import RobotVisualizationConfig
from .health import GMRHealthMonitor, GMRHealthSnapshot
from .pico_hand_style import (
    PICO_BODY_COLOR,
    PICO_CONTROLLER_COLORS,
    PICO_HAND_SIDE_COLORS,
    body_bone_segments,
    body_positions,
    has_full_pico_body,
    hand_bone_segments,
    hands_to_draw,
    solid_point_colors,
    solid_segment_colors,
)
from .keyboard_gui import attach_keyboard_gui
from .snapshot import VisualizationSnapshot


class ViewerBackend(Protocol):
    def render(self, snapshot: VisualizationSnapshot) -> None: ...
    def set_health(self, health: GMRHealthSnapshot) -> None: ...
    def set_status(self, message: str) -> None: ...
    def set_supervisor_status(self, message: str, *, color: str) -> None: ...
    def close(self) -> None: ...


class MjviserBackend:
    """Render the configured robot, two optional human body layers, and Pico hands."""

    def __init__(
        self,
        config: RobotVisualizationConfig,
        *,
        keyboard: Any | None = None,
    ) -> None:
        try:
            import mujoco
            import viser
            from mjviser import ViserMujocoScene
        except ImportError as exc:
            raise ImportError(
                "robot visualization requires the optional mujoco, mjviser, and viser packages"
            ) from exc
        self.config, self.mujoco = config, mujoco
        self.model = mujoco.MjModel.from_xml_path(str(config.mjcf_path))
        self.data = mujoco.MjData(self.model)
        self._validate_model()
        server_options = {"host": "127.0.0.1", "label": f"roboparty-teleop-{config.name}"}
        if config.port is not None:
            server_options["port"] = int(config.port)
        self.server = viser.ViserServer(**server_options)
        if config.port and self.server.get_port() != config.port:
            self.server.stop()
            raise RuntimeError(f"requested preview port {config.port} is occupied")
        self.scene = ViserMujocoScene(self.server, self.model, num_envs=1)
        self._configured_camera_target_id: int | None = None
        if self.config.tracked_body_name is not None:
            body_id = self.mujoco.mj_name2id(
                self.model, self.mujoco.mjtObj.mjOBJ_BODY, self.config.tracked_body_name
            )
            self._configured_camera_target_id = int(body_id)
        # mjviser's camera tracking is implemented by translating the complete
        # scene by -tracked_body_position. That makes the robot root look like
        # the world origin and moves fixed MuJoCo geometry with it. Clear its
        # internally selected body as well as disabling the GUI toggle's initial
        # state, so enabling that toggle cannot change the world frame later.
        self.scene._tracked_body_id = None
        self.scene.camera_tracking_enabled = False
        self.scene.create_visualization_gui(
            camera_distance=3.0, camera_azimuth=120.0, camera_elevation=20.0
        )
        self._point_handles: dict[str, Any] = {}
        self._line_handles: dict[str, Any] = {}
        self._frame_handles: dict[str, Any] = {}
        self.server.scene.add_grid(
            "/world/grid",
            plane="xy",
            position=(0.0, 0.0, 0.0),
            width=6.0,
            height=6.0,
            cell_size=0.25,
            section_size=1.0,
            infinite_grid=True,
            fade_from="origin",
            plane_color=(225, 228, 232),
            plane_opacity=0.12,
        )
        self.server.scene.add_frame(
            "/world/origin",
            show_axes=True,
            axes_length=0.25,
            axes_radius=0.008,
            origin_radius=0.012,
            position=(0.0, 0.0, 0.0),
        )
        self._health = self.server.gui.add_markdown(
            "**Retarget stream:** <Cite style={{color: '#94a3b8', display: 'inline', "
            "fontWeight: 700}}>STARTING</Cite>"
        )
        self._status = self.server.gui.add_markdown(
            "**Pipeline:** waiting for the first PICO body frame"
        )
        self._supervisor_status = self.server.gui.add_markdown(
            "**Supervisor:** waiting for the first retarget reference"
        )
        self._reference_details = self.server.gui.add_markdown(
            "**Latest retarget reference:** waiting"
        )
        attach_keyboard_gui(self.server.gui, keyboard)
        self._update_robot_scene(np.asarray(self.model.qpos0, dtype=np.float64))

    def _validate_model(self) -> None:
        expected_nq = 7 + len(self.config.joint_names)
        if int(self.model.nq) != expected_nq:
            raise ValueError(f"viewer MJCF must have nq={expected_nq}, got {self.model.nq}")
        actual = []
        for joint_id in range(int(self.model.njnt)):
            if int(self.model.jnt_qposadr[joint_id]) < 7:
                continue
            name = self.mujoco.mj_id2name(
                self.model, self.mujoco.mjtObj.mjOBJ_JOINT, joint_id
            )
            if name:
                actual.append((int(self.model.jnt_qposadr[joint_id]), str(name)))
        ordered = tuple(name for _, name in sorted(actual))
        if ordered != self.config.joint_names:
            raise ValueError(f"viewer MJCF joint order mismatch: got {ordered!r}")
        for name in self.config.body_names:
            body_id = self.mujoco.mj_name2id(
                self.model, self.mujoco.mjtObj.mjOBJ_BODY, name
            )
            if body_id < 0:
                raise ValueError(f"viewer MJCF is missing body {name!r}")

    def _update_robot_scene(self, qpos: np.ndarray) -> None:
        if qpos.shape != (int(self.model.nq),):
            raise ValueError(f"viewer expected {self.model.nq} qpos values, got {qpos.shape}")
        self.data.qpos[:] = qpos
        self.data.qvel[:] = 0.0
        self.mujoco.mj_forward(self.model, self.data)
        self.scene.update_from_arrays(
            body_xpos=self.data.xpos[None, ...],
            body_xmat=self.data.xmat.reshape(1, -1, 3, 3),
            mocap_pos=np.zeros((1, 0, 3)),
            mocap_quat=np.zeros((1, 0, 4)),
            qpos=self.data.qpos[None, ...],
            qvel=self.data.qvel[None, ...],
            ctrl=self.data.ctrl[None, ...] if self.model.nu else None,
        )

    def _render_robot(self, snapshot: VisualizationSnapshot) -> None:
        qpos = snapshot.robot_qpos
        if not self.config.layers.robot_reference or not qpos:
            return
        self._update_robot_scene(np.asarray(qpos, dtype=np.float64))
        fk_handle = self._point_handles.get("robot_fk")
        fk_points = np.asarray(snapshot.robot_body_position, dtype=np.float32)
        fk_colors = np.tile(np.asarray((70, 210, 120), dtype=np.uint8), (len(fk_points), 1))
        if fk_handle is None:
            fk_handle = self.server.scene.add_point_cloud(
                "/robot_reference/fk_bodies",
                points=fk_points,
                colors=fk_colors,
                point_size=0.014,
            )
            self._point_handles["robot_fk"] = fk_handle
        else:
            fk_handle.points = fk_points
            fk_handle.colors = fk_colors
            fk_handle.visible = True

    def _render_points(self, layer: str, poses: Any, color: tuple[int, int, int]) -> None:
        handle = self._point_handles.get(layer)
        if not poses:
            if handle is not None:
                handle.visible = False
            return
        points = np.asarray([pose[0] for pose in poses.values()], dtype=np.float32)
        colors = np.tile(np.asarray(color, dtype=np.uint8), (len(points), 1))
        if handle is None:
            handle = self.server.scene.add_point_cloud(
                f"/human/{layer}", points=points, colors=colors, point_size=0.018
            )
            self._point_handles[layer] = handle
        else:
            handle.points = points
            handle.colors = colors
            handle.visible = True

    def render(self, snapshot: VisualizationSnapshot) -> None:
        self._render_robot(snapshot)
        self._render_pico_body(snapshot)
        self._render_points(
            "scaled", snapshot.scaled_body if self.config.layers.scaled_body else {},
            (40, 190, 220),
        )
        self._render_pico_hands(snapshot)
        self._render_pico_controllers(snapshot)
        left = snapshot.hands.get("left") if self.config.layers.pico_hands else None
        right = snapshot.hands.get("right") if self.config.layers.pico_hands else None
        if snapshot.robot_qpos:
            root_text = (
                f"({snapshot.robot_qpos[0]:.3f}, "
                f"{snapshot.robot_qpos[1]:.3f}, {snapshot.robot_qpos[2]:.3f}) m"
            )
        else:
            root_text = "n/a"
        self._reference_details.content = (
            f"**Latest retarget reference**  \n"
            f"sequence: `{snapshot.sequence_id}`  \n"
            f"source timestamp: `{snapshot.source_timestamp_ns}`  \n"
            f"robot root xyz: `{root_text}`  \n"
            f"normalized/scaled/FK: "
            f"`{len(snapshot.normalized_body)}/{len(snapshot.scaled_body)}/"
            f"{len(snapshot.robot_body_names)}`  \n"
            f"hands: `left {'ACTIVE' if left else 'inactive'} / "
            f"right {'ACTIVE' if right else 'inactive'}`"
        )

    def _render_pico_body(self, snapshot: VisualizationSnapshot) -> None:
        poses = snapshot.normalized_body if self.config.layers.normalized_body else {}
        positions = body_positions(poses)
        if positions is None:
            self._hide_skeleton("normalized")
            return
        self._upsert_points(
            "normalized",
            "/human/normalized/points",
            positions,
            PICO_BODY_COLOR,
            point_size=0.016,
        )
        if has_full_pico_body(poses):
            self._upsert_lines(
                "normalized",
                "/human/normalized/bones",
                body_bone_segments(positions),
                PICO_BODY_COLOR,
            )
        else:
            line = self._line_handles.get("normalized")
            if line is not None:
                line.visible = False

    def _render_pico_controllers(self, snapshot: VisualizationSnapshot) -> None:
        enabled = bool(getattr(self.config.layers, "pico_controllers", False))
        if not hasattr(self, "_frame_handles"):
            self._frame_handles = {}
        if not enabled:
            for handle in self._frame_handles.values():
                handle.visible = False
            return
        for side, color in PICO_CONTROLLER_COLORS.items():
            pose = snapshot.controllers.get(side) if getattr(snapshot, "controllers", None) else None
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

    def _render_pico_hands(self, snapshot: VisualizationSnapshot) -> None:
        drawn = hands_to_draw(snapshot.hands, enabled=self.config.layers.pico_hands)
        for side in ("left", "right"):
            positions = drawn[side]
            if positions is None:
                self._hide_skeleton(f"hand_{side}")
                continue
            color = PICO_HAND_SIDE_COLORS[side]
            self._upsert_points(
                f"hand_{side}",
                f"/human/pico_hands/{side}/points",
                positions,
                color,
                point_size=0.012,
            )
            self._upsert_lines(
                f"hand_{side}",
                f"/human/pico_hands/{side}/bones",
                hand_bone_segments(positions),
                color,
            )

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

    def _hide_skeleton(self, key: str) -> None:
        points = self._point_handles.get(key)
        if points is not None:
            points.visible = False
        line = self._line_handles.get(key)
        if line is not None:
            line.visible = False

    def set_health(self, health: GMRHealthSnapshot) -> None:
        def timing_text(value: float | None) -> str:
            return "N/A (no valid sample)" if value is None else f"{value:.1f} ms"

        age_text = (
            "waiting for first 1 s window"
            if health.age_max_1s_ms is None
            else f"{health.age_max_1s_ms:.1f} ms"
        )
        error = ""
        if health.error_message:
            error = f"  \nerror: `{escape(health.error_message)}`"
        self._health.content = (
            "**Retarget stream**  \n"
            f"state: <Cite style={{{{color: '{health.status_color}', display: 'inline', "
            f"fontWeight: 700}}}}>{health.state.value}</Cite>  \n"
            f"reference age max (1 s): <Cite style={{{{color: '{health.age_max_1s_color}', "
            f"display: 'inline', fontWeight: 700}}}}>{age_text}</Cite>  \n"
            f"PICO input age max (1 s): `{timing_text(health.pico_age_max_1s_ms)}`  \n"
            f"GMR solve time max (1 s): `{timing_text(health.gmr_duration_max_1s_ms)}`  \n"
            f"Retarget result rate: `{health.rate_hz:.1f} Hz`  \n"
            f"sequence: `{health.sequence_id if health.sequence_id is not None else '-'}`"
            f"{error}"
        )

    def set_status(self, message: str) -> None:
        self._status.content = f"**Pipeline:** {escape(message)}"

    def set_supervisor_status(self, message: str, *, color: str) -> None:
        self._supervisor_status.content = (
            "**Supervisor:** "
            f"<Cite style={{{{color: '{escape(color)}', display: 'inline', "
            f"fontWeight: 700}}}}>{escape(message)}</Cite>"
        )

    def close(self) -> None:
        self.server.stop()


class AsyncMjviserObserver:
    """Own a viewer worker; producers only replace one in-memory snapshot."""

    def __init__(
        self,
        config: RobotVisualizationConfig,
        *,
        backend_factory: Callable[[RobotVisualizationConfig], ViewerBackend] | None = None,
        render_hz: float = 30.0,
        required: bool = False,
        keyboard: Any | None = None,
    ) -> None:
        if render_hz <= 0:
            raise ValueError("render_hz must be positive")
        self.config = config
        self.keyboard = keyboard
        self.backend_factory = backend_factory or (
            lambda viewer_config: MjviserBackend(viewer_config, keyboard=keyboard)
        )
        self.render_hz = float(render_hz)
        self.required = bool(required)
        self._initialized = threading.Event()
        self._condition = threading.Condition()
        self._snapshot: VisualizationSnapshot | None = None
        self._generation = 0
        self._status_message: str | None = None
        self._status_generation = 0
        self._supervisor_status_message: str | None = None
        self._supervisor_status_color = "#94a3b8"
        self._supervisor_status_generation = 0
        self._stop = False
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._health_monitor = GMRHealthMonitor(config.gmr_health)

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self) -> None:
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                return
            self._initialized.clear()
            self._stop, self._error = False, None
            self._thread = threading.Thread(
                target=self._run, name="teleop-mjviser", daemon=True
            )
            self._thread.start()

    def wait_ready(self, timeout_s: float = 30.0) -> None:
        if self.required:
            if not self._initialized.wait(timeout_s):
                raise TimeoutError("required viewer did not initialize")
            self.raise_if_failed()

    def submit(self, snapshot: VisualizationSnapshot) -> None:
        if not isinstance(snapshot, VisualizationSnapshot):
            raise TypeError("viewer observer requires a VisualizationSnapshot")
        with self._condition:
            if self._stop:
                return
            self._health_monitor.observe(
                sequence_id=snapshot.sequence_id,
                source_timestamp_ns=snapshot.source_timestamp_ns,
            )
            self._snapshot = snapshot
            self._generation += 1
            self._condition.notify()

    def set_health_error(self, message: str) -> None:
        """Expose a producer-side retarget failure until the next successful result."""

        with self._condition:
            if self._stop:
                return
            self._health_monitor.set_error(message)
            self._condition.notify()

    def on_source_sample(self, frame: Any) -> None:
        self._health_monitor.observe_pico_frame(frame)

    def on_gmr_timing(self, duration_ms: float) -> None:
        self._health_monitor.observe_gmr_duration(duration_ms)

    @property
    def health(self) -> GMRHealthSnapshot:
        return self._health_monitor.snapshot()

    def set_status(self, message: str) -> None:
        with self._condition:
            if self._stop:
                return
            self._status_message = str(message)
            self._status_generation += 1
            self._condition.notify()

    def set_supervisor_status(self, message: str, *, color: str = "#94a3b8") -> None:
        with self._condition:
            if self._stop:
                return
            self._supervisor_status_message = str(message)
            self._supervisor_status_color = str(color)
            self._supervisor_status_generation += 1
            self._condition.notify()

    def raise_if_failed(self) -> None:
        if self.required and self._error is not None:
            raise RuntimeError("required mjviser observer failed") from self._error

    def _run(self) -> None:
        backend: ViewerBackend | None = None
        generation = 0
        status_generation = 0
        supervisor_status_generation = 0
        period_s = 1.0 / self.render_hz
        try:
            backend = self.backend_factory(self.config)
            self._initialized.set()
            while True:
                with self._condition:
                    if self._stop:
                        return
                    snapshot = self._snapshot
                    render_snapshot = self._generation > generation
                    update_status = self._status_generation > status_generation
                    update_supervisor_status = (
                        self._supervisor_status_generation
                        > supervisor_status_generation
                    )
                    generation = self._generation
                    status_generation = self._status_generation
                    supervisor_status_generation = self._supervisor_status_generation
                    status_message = self._status_message
                    supervisor_status_message = self._supervisor_status_message
                    supervisor_status_color = self._supervisor_status_color
                started = time.monotonic()
                if update_status and status_message is not None:
                    setter = getattr(backend, "set_status", None)
                    if setter is not None:
                        setter(status_message)
                if (
                    update_supervisor_status
                    and supervisor_status_message is not None
                ):
                    setter = getattr(backend, "set_supervisor_status", None)
                    if setter is not None:
                        setter(
                            supervisor_status_message,
                            color=supervisor_status_color,
                        )
                if render_snapshot and snapshot is not None:
                    backend.render(snapshot)
                health_setter = getattr(backend, "set_health", None)
                if health_setter is not None:
                    health_setter(self._health_monitor.snapshot())
                remaining = period_s - (time.monotonic() - started)
                if remaining > 0:
                    with self._condition:
                        self._condition.wait_for(lambda: self._stop, timeout=remaining)
                        if self._stop:
                            return
        except BaseException as exc:
            self._error = exc
            print(f"mjviser observer disabled after error: {exc}", file=sys.stderr)
        finally:
            self._initialized.set()
            if backend is not None:
                try:
                    backend.close()
                except BaseException as exc:
                    if self._error is None:
                        self._error = exc

    def close(self, *, timeout_s: float = 1.0) -> None:
        with self._condition:
            self._stop = True
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, timeout_s))
        self._thread = thread if thread is not None and thread.is_alive() else None
