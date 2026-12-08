"""Shared RP1 body processor: align, retarget backend, FK, visualization."""

from __future__ import annotations

from collections import deque
from typing import Any, Callable, Mapping, Protocol

import numpy as np

from ..contract import BODY_JOINT_NAMES
from .base import ProcessorFrameError, RobotReference, require_components
from .body_alignment import LiveBodyAligner


class BodyRetargeter(Protocol):
    def retarget(self, aligned_poses: Mapping[str, Any]) -> Any:
        """Return a 31-D floating-base qpos with root quaternion wxyz."""

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """Return IK-direct scaled PICO poses for the viewer, or None."""

    def scale_for_anchor(self, anchor: str) -> float:
        """Scale exposed for the legacy full-body display completion helper."""

    def on_tracking_lost(self) -> None:
        """Reset backend continuity after Body loss."""

    def visualization_source(self) -> Any:
        """Optional object used as a MuJoCo FK fallback for the robot layer."""

    def close(self) -> None:
        """Release worker or native solver resources."""


class PassthroughBodyRetargeter:
    """Zero-dependency ``retargeter: none`` backend that bypasses IK solvers."""

    def __init__(
        self,
        *,
        joint_count: int = 28,
        default_qpos: Any | None = None,
    ) -> None:
        self._joint_count = int(joint_count)
        if self._joint_count < 0:
            raise ValueError("joint_count must be non-negative")
        if default_qpos is not None:
            q = np.asarray(default_qpos, dtype=np.float64).reshape(-1)
            if q.size != self._joint_count + 7 or not np.all(np.isfinite(q)):
                raise ValueError(
                    f"default_qpos must have {self._joint_count + 7} finite values"
                )
            self._base_qpos = q.copy()
        else:
            self._base_qpos = np.zeros(self._joint_count + 7, dtype=np.float64)
            self._base_qpos[2] = 0.78
            self._base_qpos[3] = 1.0
        self._last_duration_ms: float | None = 0.0

    @property
    def last_gmr_duration_ms(self) -> float | None:
        return self._last_duration_ms

    def start(self) -> None:
        pass

    def retarget(self, aligned_poses: Mapping[str, Any]) -> np.ndarray:
        qpos = self._base_qpos.copy()
        root_pose = aligned_poses.get("Pelvis") or aligned_poses.get("Hips")
        if root_pose is not None and len(root_pose) == 2:
            pos = np.asarray(root_pose[0], dtype=np.float64).reshape(-1)
            quat = np.asarray(root_pose[1], dtype=np.float64).reshape(-1)
            if pos.shape == (3,) and np.all(np.isfinite(pos)):
                qpos[:3] = pos
            if quat.shape == (4,) and np.all(np.isfinite(quat)):
                norm = float(np.linalg.norm(quat))
                if norm >= 1e-8:
                    qpos[3:7] = quat / norm
        return qpos

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        del aligned_poses
        return None

    def scale_for_anchor(self, anchor: str) -> float:
        del anchor
        return 1.0

    def on_tracking_lost(self) -> None:
        pass

    def visualization_source(self) -> Any:
        return None

    def close(self) -> None:
        pass


def human_visualization_layer(
    body: Mapping[str, Any],
    *,
    body_names: tuple[str, ...] | None = None,
    direct_gmr_mask: tuple[bool, ...] | None = None,
    direct_ik_mask: tuple[bool, ...] | None = None,
    completion_method: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    names = (
        BODY_JOINT_NAMES
        if body_names is None
        else tuple(str(name) for name in body_names)
    )
    selected_names = set(names)
    if len(set(names)) != len(names):
        raise ValueError("visualization body_names contains duplicates")
    unknown = selected_names - set(BODY_JOINT_NAMES)
    if unknown:
        raise ValueError(f"visualization body_names contains unknown joints: {sorted(unknown)}")
    canonical_names = tuple(name for name in BODY_JOINT_NAMES if name in selected_names)
    if names != canonical_names:
        raise ValueError("visualization body_names must follow canonical body order")

    positions: list[tuple[float, float, float]] = []
    quaternions: list[tuple[float, float, float, float]] = []
    for name in names:
        pose = body.get(name)
        if pose is None:
            raise ValueError(f"visualization body layer is missing {name!r}")
        position = np.asarray(pose[0], dtype=np.float64).reshape(-1)
        quaternion = np.asarray(pose[1], dtype=np.float64).reshape(-1)
        if position.shape != (3,) or quaternion.shape != (4,):
            raise ValueError(f"visualization pose {name!r} has an invalid shape")
        if not np.all(np.isfinite(position)) or not np.all(np.isfinite(quaternion)):
            raise ValueError(f"visualization pose {name!r} contains a non-finite value")
        norm = float(np.linalg.norm(quaternion))
        if norm < 1e-8:
            raise ValueError(f"visualization pose {name!r} has a zero quaternion")
        quaternion = quaternion / norm
        positions.append(tuple(float(value) for value in position))
        quaternions.append(tuple(float(value) for value in quaternion))
    layer = {
        "body_names": names,
        "body_pos_w": tuple(positions),
        "body_quat_w": tuple(quaternions),
    }
    mask = direct_ik_mask if direct_ik_mask is not None else direct_gmr_mask
    if mask is not None:
        if len(mask) != len(names):
            raise ValueError("direct IK mask must match visualization body_names")
        layer["direct_gmr_mask"] = mask
        layer["direct_ik_mask"] = mask
    if completion_method is not None:
        if len(completion_method) != len(names):
            raise ValueError("completion_method must match visualization body_names")
        layer["completion_method"] = completion_method
    return layer


def sparse_scaled_visualization_layer(body: Mapping[str, Any]) -> dict[str, Any]:
    """Encode only the canonical joints emitted directly by a retarget backend."""

    source_names = tuple(str(name) for name in body)
    unknown = set(source_names) - set(BODY_JOINT_NAMES)
    if unknown:
        raise ValueError(f"scaled visualization contains unknown joints: {sorted(unknown)}")
    selected_names = set(source_names)
    names = tuple(name for name in BODY_JOINT_NAMES if name in selected_names)
    direct_mask = (True,) * len(names)
    return human_visualization_layer(
        body,
        body_names=names,
        direct_ik_mask=direct_mask,
        completion_method=("direct_ik",) * len(names),
    )


def scale_from_table(table: Any, anchor: str) -> float:
    if not isinstance(table, Mapping):
        return 1.0
    value = np.asarray(table.get(anchor, 1.0), dtype=np.float64).reshape(-1)
    if value.size != 1 or not np.isfinite(value[0]):
        return 1.0
    return float(value[0])


def complete_scaled_human_data(
    scale_for_anchor: Callable[[str], float],
    aligned_body: Mapping[str, Any],
    scaled_body: Mapping[str, Any],
) -> tuple[dict[str, Any], tuple[bool, ...], tuple[str, ...]]:
    """Legacy full-body completion helper retained for compatibility.

    Live RP1 viewers consume :func:`sparse_scaled_visualization_layer` instead.
    """

    completed: dict[str, Any] = {
        str(name): [
            np.asarray(pose[0], dtype=np.float64).copy(),
            np.asarray(pose[1], dtype=np.float64).copy(),
        ]
        for name, pose in scaled_body.items()
        if name in BODY_JOINT_NAMES
    }
    direct_names = frozenset(completed)
    methods = {name: "direct_ik" for name in direct_names}

    def aligned_position(name: str) -> np.ndarray:
        return np.asarray(aligned_body[name][0], dtype=np.float64)

    def aligned_quaternion(name: str) -> np.ndarray:
        return np.asarray(aligned_body[name][1], dtype=np.float64).copy()

    def anchored(name: str, anchor: str) -> None:
        if name in completed:
            return
        if anchor not in completed:
            raise ValueError(f"cannot complete scaled body {name!r}: anchor {anchor!r} is missing")
        scale = float(scale_for_anchor(anchor))
        position = np.asarray(completed[anchor][0], dtype=np.float64) + scale * (
            aligned_position(name) - aligned_position(anchor)
        )
        completed[name] = [position, aligned_quaternion(name)]
        methods[name] = f"anchor_local_offset:{anchor}"

    if "Pelvis" not in completed or "Spine3" not in completed:
        raise ValueError("scaled visualization completion requires direct Pelvis and Spine3 targets")
    pelvis_in = aligned_position("Pelvis")
    spine3_in = aligned_position("Spine3")
    axis = spine3_in - pelvis_in
    denominator = float(np.dot(axis, axis))
    if denominator < 1e-12:
        raise ValueError("cannot interpolate scaled spine from coincident Pelvis and Spine3")
    for name in ("Spine1", "Spine2"):
        if name in completed:
            continue
        ratio = float(np.clip(np.dot(aligned_position(name) - pelvis_in, axis) / denominator, 0.0, 1.0))
        position = np.asarray(completed["Pelvis"][0], dtype=np.float64) + ratio * (
            np.asarray(completed["Spine3"][0], dtype=np.float64)
            - np.asarray(completed["Pelvis"][0], dtype=np.float64)
        )
        completed[name] = [position, aligned_quaternion(name)]
        methods[name] = "pelvis_spine3_projection"

    for name, anchor in (
        ("Left_Foot", "Left_Ankle"),
        ("Right_Foot", "Right_Ankle"),
        ("Left_Hand", "Left_Wrist"),
        ("Right_Hand", "Right_Wrist"),
        ("Neck", "Spine3"),
        ("Head", "Spine3"),
        ("Left_Collar", "Left_Shoulder"),
        ("Right_Collar", "Right_Shoulder"),
    ):
        anchored(name, anchor)

    missing = set(BODY_JOINT_NAMES) - set(completed)
    if missing:
        raise ValueError(f"scaled visualization completion is missing joints: {sorted(missing)}")
    direct_mask = tuple(name in direct_names for name in BODY_JOINT_NAMES)
    completion_method = tuple(methods[name] for name in BODY_JOINT_NAMES)
    return completed, direct_mask, completion_method


def robot_visualization_layer(source: Any, qpos: Any, extra: Mapping[str, Any]) -> dict[str, Any]:
    metadata = extra.get("metadata", {})
    names = tuple(str(name) for name in metadata.get("body_names", ()))
    positions = extra.get("body_position")
    quaternions = extra.get("body_orientation")

    if positions is None or quaternions is None:
        configuration = getattr(source, "configuration", None)
        model = getattr(configuration, "model", None)
        data = getattr(configuration, "data", None)
        if model is not None and data is not None:
            try:
                import mujoco

                resolved_names: list[str] = []
                body_ids: list[int] = []
                for body_id in range(int(model.nbody)):
                    name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body_id)
                    if name and body_id != 0 and str(name) != "world":
                        resolved_names.append(str(name))
                        body_ids.append(body_id)
                names = tuple(resolved_names)
                positions = np.asarray(data.xpos[body_ids], dtype=np.float64)
                quaternions = np.asarray(data.xquat[body_ids], dtype=np.float64)
            except (ImportError, AttributeError, TypeError, ValueError):
                names, positions, quaternions = (), np.empty((0, 3)), np.empty((0, 4))

    qpos_tuple = tuple(float(value) for value in np.asarray(qpos, dtype=np.float64).reshape(-1))
    position_array = np.asarray(positions if positions is not None else (), dtype=np.float64).reshape(-1, 3)
    quaternion_array = np.asarray(quaternions if quaternions is not None else (), dtype=np.float64).reshape(-1, 4)
    if not names:
        return {
            "qpos": qpos_tuple,
            "body_names": (),
            "body_pos_w": (),
            "body_quat_w": (),
        }
    if position_array.shape[0] != len(names) or quaternion_array.shape[0] != len(names):
        raise ValueError("robot visualization FK arrays do not match body_names")
    if not np.all(np.isfinite(position_array)) or not np.all(np.isfinite(quaternion_array)):
        raise ValueError("robot visualization FK contains a non-finite value")
    return {
        "qpos": qpos_tuple,
        "body_names": names,
        "body_pos_w": tuple(tuple(float(value) for value in row) for row in position_array),
        "body_quat_w": tuple(tuple(float(value) for value in row) for row in quaternion_array),
    }


class RP1BodyProcessor:
    """Align a 24-point body and emit a 31-D RP1 reference via a retarget backend."""

    required_components = frozenset({"body"})
    update_components = frozenset({"body"})

    def __init__(
        self,
        backend: Any,
        *,
        name: str = "rp1_gmr",
        reference_builder: Callable[[Any, Any], dict[str, Any]] | None = None,
        body_aligner: LiveBodyAligner | None = None,
        align_pelvis_xy_yaw: bool = True,
        min_link_height_m: float = 0.01,
        height_strategy: str = "bootstrap",
        height_bootstrap_frames: int = 30,
        capture_visualization: bool = False,
        visualization_required: bool = False,
        joint_count: int = 24,
    ) -> None:
        self.name = str(name)
        self._backend = backend
        self._reference_builder = reference_builder
        self._joint_count = joint_count
        self._capture_visualization = bool(capture_visualization)
        self._visualization_required = bool(visualization_required)
        self._runtime_errors: deque[ProcessorFrameError] = deque(maxlen=32)
        self._retarget_attempted = False
        self._body_aligner = body_aligner or LiveBodyAligner(
            align_pelvis_xy_yaw=align_pelvis_xy_yaw,
            min_link_height_m=min_link_height_m,
            height_strategy=height_strategy,
            bootstrap_frames=height_bootstrap_frames,
        )

    @staticmethod
    def component_timestamps(frame: Any) -> dict[str, int]:
        return {"body": frame.body.timestamp_ns}

    @property
    def last_gmr_duration_ms(self) -> float | None:
        if not self._retarget_attempted:
            return None
        return getattr(self._backend, "last_gmr_duration_ms", None)

    def on_tracking_lost(self) -> None:
        self._body_aligner.reset_continuity()
        callback = getattr(self._backend, "on_tracking_lost", None)
        if callback is not None:
            callback()

    def start(self) -> None:
        starter = getattr(self._backend, "start", None)
        if starter is not None:
            starter()

    def close(self) -> None:
        closer = getattr(self._backend, "close", None)
        if closer is not None:
            closer()

    def drain_runtime_errors(self) -> tuple[ProcessorFrameError, ...]:
        """Return optional-stage errors produced while preserving a reference."""

        errors = tuple(self._runtime_errors)
        self._runtime_errors.clear()
        return errors

    def process(self, frame: Any) -> RobotReference:
        self._retarget_attempted = False
        self._runtime_errors.clear()
        require_components(frame, self.required_components, self.name)
        body = frame.body
        body_pose_dict = body.to_named_pose_dict()
        try:
            alignment = self._body_aligner.process(body_pose_dict)
        except Exception as exc:
            raise ProcessorFrameError(self.name, "alignment", exc) from exc
        try:
            self._retarget_attempted = True
            qpos = np.asarray(
                self._backend.retarget(alignment.poses), dtype=np.float64
            ).reshape(-1)
        except Exception as exc:
            raise ProcessorFrameError(self.name, "gmr", exc) from exc
        qpos_size = int(qpos.size)
        if qpos_size != self._joint_count + 7:
            error = ValueError(
                "RP1 body retargeter must return a floating-base qpos with "
                f"{self._joint_count + 7} values; got {qpos_size}"
            )
            raise ProcessorFrameError(self.name, "gmr", error) from error
        if not np.all(np.isfinite(qpos)):
            error = ValueError("RP1 body retargeter returned a non-finite qpos")
            raise ProcessorFrameError(self.name, "gmr", error) from error
        try:
            extra = (
                self._reference_builder(qpos, frame)
                if self._reference_builder is not None
                else {}
            )
            if not isinstance(extra, Mapping):
                raise TypeError("RP1 reference builder must return a mapping")
            extra_metadata = extra.get("metadata", {})
            if not isinstance(extra_metadata, Mapping):
                raise TypeError("RP1 reference builder metadata must be a mapping")
        except Exception as exc:
            raise ProcessorFrameError(self.name, "fk", exc) from exc
        root_position, root_orientation, joint_position = qpos[:3], qpos[3:7], qpos[7:]
        visualization = None
        if self._capture_visualization:
            try:
                scaled_human_data = self._backend.scaled_human_poses(alignment.poses)
                if not isinstance(scaled_human_data, Mapping):
                    raise ValueError(
                        "visualization capture requires backend.scaled_human_poses"
                    )
                source = getattr(
                    self._backend, "visualization_source", lambda: None
                )()
                visualization = {
                    "schema_version": 1,
                    "frame_id": "xrobot_right_handed",
                    "position_units": "m",
                    "quaternion_order": "wxyz",
                    "normalized_body": human_visualization_layer(body_pose_dict),
                    "scaled_body": sparse_scaled_visualization_layer(
                        scaled_human_data
                    ),
                    "robot_reference": robot_visualization_layer(source, qpos, extra),
                }
            except Exception as exc:
                error = ProcessorFrameError(
                    self.name, "producer_visualization", exc
                )
                if self._visualization_required:
                    raise error from exc
                self._runtime_errors.append(error)
        processor_metadata = {
            "body_timestamp_ns": body.timestamp_ns,
            "received_timestamp_ns": frame.received_timestamp_ns,
            "body_alignment": {
                "relative_yaw_wxyz": alignment.relative_yaw_wxyz,
                "xy_translation_m": alignment.xy_translation_m,
                "height_offset_m": alignment.height_offset_m,
            },
            **extra_metadata,
        }
        if visualization is not None:
            processor_metadata["visualization"] = visualization
        return RobotReference(
            sequence_id=frame.sequence_id,
            source_timestamp_ns=frame.source_timestamp_ns,
            processor=self.name,
            joint_position=joint_position,
            root_position=root_position,
            root_orientation=root_orientation,
            body_position=extra.get("body_position"),
            body_orientation=extra.get("body_orientation"),
            metadata=processor_metadata,
        )

    def visualization_snapshot(
        self,
        frame: Any,
        reference: RobotReference,
        *,
        armed: bool = False,
    ) -> Any | None:
        """Build the viewer snapshot while keeping its schema out of the pipeline."""

        if not self._capture_visualization:
            return None
        from ..visualization.snapshot import VisualizationSnapshot, controllers_from_frame, hands_from_frame

        visualization = reference.metadata.get("visualization")
        if visualization is None:
            return None
        if not isinstance(visualization, Mapping) or visualization.get("schema_version") != 1:
            raise ValueError("RP1 visualization metadata schema_version must be 1")

        def pose_map(layer_name: str, *, require_complete: bool) -> dict[str, Any]:
            layer = visualization.get(layer_name)
            if not isinstance(layer, Mapping):
                raise ValueError(f"RP1 visualization metadata is missing {layer_name}")
            names = tuple(layer.get("body_names", ()))
            positions = tuple(layer.get("body_pos_w", ()))
            quaternions = tuple(layer.get("body_quat_w", ()))
            if not len(names) == len(positions) == len(quaternions):
                raise ValueError(f"RP1 {layer_name} body arrays must have equal lengths")
            if len(set(names)) != len(names):
                raise ValueError(f"RP1 {layer_name} body_names contains duplicates")
            unknown = set(names) - set(BODY_JOINT_NAMES)
            if unknown:
                raise ValueError(
                    f"RP1 {layer_name} contains unknown joints: {sorted(unknown)}"
                )
            canonical_names = tuple(
                name for name in BODY_JOINT_NAMES if name in set(names)
            )
            if names != canonical_names:
                raise ValueError(
                    f"RP1 {layer_name} body_names must follow canonical body order"
                )
            if require_complete and names != BODY_JOINT_NAMES:
                raise ValueError(
                    f"RP1 {layer_name} must contain all 24 canonical body poses"
                )
            return {
                str(name): (position, quaternion)
                for name, position, quaternion in zip(names, positions, quaternions)
            }

        robot = visualization.get("robot_reference")
        if robot is None:
            robot = {}
        if not isinstance(robot, Mapping):
            raise ValueError("RP1 visualization metadata is missing robot_reference")
        qpos = tuple(robot.get("qpos", ()))
        if qpos and len(qpos) != self._joint_count + 7:
            raise ValueError(f"RP1 visualization robot qpos must contain {self._joint_count + 7} values")
        robot_body_names = tuple(robot.get("body_names", ()))
        robot_body_position = tuple(robot.get("body_pos_w", ()))
        robot_body_orientation = tuple(robot.get("body_quat_w", ()))
        if robot_body_names and not (
            len(robot_body_names)
            == len(robot_body_position)
            == len(robot_body_orientation)
        ):
            raise ValueError("RP1 robot_reference visualization layer body arrays must match")
        return VisualizationSnapshot(
            sequence_id=reference.sequence_id,
            source_timestamp_ns=reference.source_timestamp_ns,
            robot_qpos=qpos,
            robot_body_names=robot_body_names,
            robot_body_position=robot_body_position,
            robot_body_orientation=robot_body_orientation,
            normalized_body=pose_map("normalized_body", require_complete=True),
            scaled_body=pose_map("scaled_body", require_complete=False),
            hands=hands_from_frame(frame),
            controllers=controllers_from_frame(frame),
            armed=bool(armed),
        )
