#!/usr/bin/env python3
"""Standalone HHTools live retarget worker.

This file must run under the HHTools Python 3.12 environment and must not
import ``roboparty_teleop``. The teleop process talks to it with one JSON object
per line on stdin/stdout.

Live PICO rest defaults to a bind T-pose reconstructed from bone lengths, not
the first incoming frame. Frame-0 rest baked whatever pose the operator held
at startup into ``q_offset`` / ``t_offset`` for the whole session.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import traceback
from pathlib import Path
from typing import Any

import numpy as np


PICO_TO_CANONICAL = {
    "Pelvis": "hips",
    "Spine1": "spine",
    "Spine3": "chest",
    "Neck": "neck",
    "Head": "head",
    "Left_Shoulder": "left_shoulder",
    "Left_Elbow": "left_elbow",
    "Left_Wrist": "left_wrist",
    "Right_Shoulder": "right_shoulder",
    "Right_Elbow": "right_elbow",
    "Right_Wrist": "right_wrist",
    "Left_Hip": "left_hip",
    "Left_Knee": "left_knee",
    "Left_Ankle": "left_ankle",
    "Left_Foot": "left_foot",
    "Right_Hip": "right_hip",
    "Right_Knee": "right_knee",
    "Right_Ankle": "right_ankle",
    "Right_Foot": "right_foot",
}

CANONICAL_TO_PICO = {canonical: pico for pico, canonical in PICO_TO_CANONICAL.items()}

_REST_POSES = ("bind", "frame0")


def _parse_rest_pose(value: str) -> str:
    mode = str(value or "bind").strip().lower()
    if mode not in _REST_POSES:
        raise ValueError(f"rest_pose must be one of {_REST_POSES}; got {value!r}")
    return mode

CANONICAL_JOINT_ORDER = (
    "hips",
    "spine",
    "chest",
    "neck",
    "head",
    "left_shoulder",
    "left_elbow",
    "left_wrist",
    "right_shoulder",
    "right_elbow",
    "right_wrist",
    "left_hip",
    "left_knee",
    "left_ankle",
    "left_foot",
    "right_hip",
    "right_knee",
    "right_ankle",
    "right_foot",
)

CANONICAL_PARENTS = {
    "hips": None,
    "spine": "hips",
    "chest": "spine",
    "neck": "chest",
    "head": "neck",
    "left_shoulder": "chest",
    "left_elbow": "left_shoulder",
    "left_wrist": "left_elbow",
    "right_shoulder": "chest",
    "right_elbow": "right_shoulder",
    "right_wrist": "right_elbow",
    "left_hip": "hips",
    "left_knee": "left_hip",
    "left_ankle": "left_knee",
    "left_foot": "left_ankle",
    "right_hip": "hips",
    "right_knee": "right_hip",
    "right_ankle": "right_knee",
    "right_foot": "right_ankle",
}

# Keep in sync with roboparty_teleop.processors.rp1_fk.RP1_*DOF_JOINT_NAMES.
RP1_24DOF_JOINT_NAMES = (
    "left_hip_pitch_joint",
    "left_hip_roll_joint",
    "left_hip_yaw_joint",
    "left_knee_joint",
    "left_ankle_pitch_joint",
    "left_ankle_roll_joint",
    "right_hip_pitch_joint",
    "right_hip_roll_joint",
    "right_hip_yaw_joint",
    "right_knee_joint",
    "right_ankle_pitch_joint",
    "right_ankle_roll_joint",
    "waist_roll_joint",
    "waist_yaw_joint",
    "left_shoulder_pitch_joint",
    "left_shoulder_roll_joint",
    "left_shoulder_yaw_joint",
    "left_elbow_joint",
    "left_wrist_roll_joint",
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
)

RP1_28DOF_JOINT_NAMES = (
    "left_hip_pitch_joint",
    "left_hip_roll_joint",
    "left_hip_yaw_joint",
    "left_knee_joint",
    "left_ankle_pitch_joint",
    "left_ankle_roll_joint",
    "right_hip_pitch_joint",
    "right_hip_roll_joint",
    "right_hip_yaw_joint",
    "right_knee_joint",
    "right_ankle_pitch_joint",
    "right_ankle_roll_joint",
    "waist_roll_joint",
    "waist_yaw_joint",
    "left_shoulder_pitch_joint",
    "left_shoulder_roll_joint",
    "left_shoulder_yaw_joint",
    "left_elbow_joint",
    "left_wrist_roll_joint",
    "left_wrist_yaw_joint",
    "left_wrist_pitch_joint",
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
    "right_wrist_yaw_joint",
    "right_wrist_pitch_joint",
)

PICO_JOINT_NAMES = (
    "Pelvis",
    "Left_Hip",
    "Right_Hip",
    "Spine1",
    "Left_Knee",
    "Right_Knee",
    "Spine2",
    "Left_Ankle",
    "Right_Ankle",
    "Spine3",
    "Left_Foot",
    "Right_Foot",
    "Neck",
    "Left_Collar",
    "Right_Collar",
    "Head",
    "Left_Shoulder",
    "Right_Shoulder",
    "Left_Elbow",
    "Right_Elbow",
    "Left_Wrist",
    "Right_Wrist",
    "Left_Hand",
    "Right_Hand",
)


# Libraries such as Warp print CUDA banners on stdout. Keep the JSON-line
# protocol on the original stdout and send everything else to stderr.
_PROTOCOL_OUT = sys.stdout


def _emit(payload: dict[str, Any]) -> None:
    _PROTOCOL_OUT.write(json.dumps(payload, separators=(",", ":")) + "\n")
    _PROTOCOL_OUT.flush()


def _redirect_library_stdout() -> None:
    if sys.stdout is not sys.stderr:
        sys.stdout = sys.stderr


def _wxyz_to_xyzw(quaternion: Any) -> np.ndarray:
    values = np.asarray(quaternion, dtype=np.float64).reshape(4)
    return np.asarray((values[1], values[2], values[3], values[0]), dtype=np.float32)


def _xyzw_to_wxyz(quaternion: Any) -> list[float]:
    values = np.asarray(quaternion, dtype=np.float64).reshape(4)
    return [float(values[3]), float(values[0]), float(values[1]), float(values[2])]


def _canonical_arrays(positions: Any, quaternions_wxyz: Any) -> tuple[np.ndarray, np.ndarray]:
    pico_pos = np.asarray(positions, dtype=np.float64).reshape(len(PICO_JOINT_NAMES), 3)
    pico_quat = np.asarray(quaternions_wxyz, dtype=np.float64).reshape(len(PICO_JOINT_NAMES), 4)
    names = list(CANONICAL_JOINT_ORDER)
    out_pos = np.empty((len(names), 3), dtype=np.float32)
    out_quat = np.empty((len(names), 4), dtype=np.float32)
    pico_index = {name: index for index, name in enumerate(PICO_JOINT_NAMES)}
    for index, canonical in enumerate(names):
        source = pico_index[CANONICAL_TO_PICO[canonical]]
        out_pos[index] = pico_pos[source]
        out_quat[index] = _wxyz_to_xyzw(pico_quat[source])
    return out_pos, out_quat


def _parent_indices() -> list[int]:
    names = list(CANONICAL_JOINT_ORDER)
    return [
        -1 if CANONICAL_PARENTS[name] is None else names.index(CANONICAL_PARENTS[name])
        for name in names
    ]


def _build_motion(positions: np.ndarray, quaternions_xyzw: np.ndarray, *, framerate: float):
    from hhtools.core.hierarchy import Hierarchy
    from hhtools.core.motion import Motion

    stacked_pos = np.asarray(positions, dtype=np.float32)
    stacked_quat = np.asarray(quaternions_xyzw, dtype=np.float32)
    if stacked_pos.ndim != 3:
        raise ValueError("live motion positions must have shape (F, J, 3)")
    hierarchy = Hierarchy.from_parent_indices(list(CANONICAL_JOINT_ORDER), np.asarray(_parent_indices(), dtype=np.int32))
    return Motion(
        name="pico_live",
        hierarchy=hierarchy,
        positions=stacked_pos,
        quaternions=stacked_quat,
        framerate=float(framerate),
        up_axis="Z",
        source_format="pico_xrobot",
    )


def _remap_qpos(
    joint_q: np.ndarray,
    dof_names: tuple[str, ...],
    *,
    output_joint_names: tuple[str, ...] = RP1_24DOF_JOINT_NAMES,
) -> list[float]:
    row = np.asarray(joint_q, dtype=np.float64).reshape(-1)
    if row.size < 7:
        raise ValueError(f"HHTools joint_q is too short: {row.size}")
    root = row[:7]
    dofs = row[7:]
    if len(dof_names) != dofs.size:
        raise ValueError(
            f"HHTools dof count {dofs.size} does not match names {len(dof_names)}"
        )
    by_name = {name: float(value) for name, value in zip(dof_names, dofs)}
    missing = [name for name in output_joint_names if name not in by_name]
    if missing:
        raise ValueError(f"HHTools output is missing RP1 joints: {missing}")
    root_wxyz = _xyzw_to_wxyz(root[3:7])
    ordered = [by_name[name] for name in output_joint_names]
    return [float(root[0]), float(root[1]), float(root[2]), *root_wxyz, *ordered]


def _seed_model_joint_q(pipeline: Any, joint_q: Any) -> bool:
    """Copy the last solved robot q into Newton ``model.joint_q``.

    ``NewtonBasicPipeline.run()`` seeds from ``model.joint_q`` (URDF rest
    unless we overwrite it). With ``persist_ik_solver``, later ticks reuse
    the captured solver and skip ``reset()``; this seed is then unused.
    """

    model = getattr(getattr(pipeline, "ctx", None), "model", None)
    storage = getattr(model, "joint_q", None)
    source = np.asarray(joint_q, dtype=np.float32).reshape(-1)
    if storage is None or source.size == 0 or not np.all(np.isfinite(source)):
        return False
    if hasattr(storage, "numpy") and hasattr(storage, "assign"):
        dest = np.asarray(storage.numpy(), dtype=np.float32).reshape(-1).copy()
        dest[: min(source.size, dest.size)] = source[: min(source.size, dest.size)]
        storage.assign(dest.reshape(storage.shape))
        return True
    dest = np.asarray(storage, dtype=np.float32).reshape(-1)
    if dest.size == 0:
        return False
    dest = dest.copy()
    dest[: min(source.size, dest.size)] = source[: min(source.size, dest.size)]
    try:
        storage[...] = dest.reshape(np.asarray(storage).shape)
    except (TypeError, ValueError):
        return False
    return True


def _empty_live_ik_state() -> dict[str, Any]:
    return {
        "solver": None,
        "joint_q": None,
        "positions": None,
        "rotations": None,
        "vec3": None,
        "quat": None,
    }


def _clear_live_persistent_ik(pipeline: Any) -> None:
    state = getattr(pipeline, "_live_persistent_ik", None)
    if isinstance(state, dict):
        state.update(_empty_live_ik_state())


def _split_ik_objectives(solver: Any) -> tuple[list[Any], list[Any]]:
    objectives = list(getattr(solver, "objectives", ()) or ())
    positions = [item for item in objectives if hasattr(item, "set_target_position")]
    rotations = [item for item in objectives if hasattr(item, "set_target_rotation")]
    return positions, rotations


def _stack_live_source_frames(
    current_pos: Any,
    current_quat: Any,
    previous: Any,
    *,
    reset: bool,
    warmup_frames: int,
    persist_ik_solver: bool,
) -> tuple[np.ndarray, np.ndarray]:
    """Build the live source clip: warmup, one current frame, or prev+current."""

    if reset or previous is None:
        repeats = max(1, int(warmup_frames))
        return (
            np.repeat(current_pos[None, :, :], repeats, axis=0),
            np.repeat(current_quat[None, :, :], repeats, axis=0),
        )
    if persist_ik_solver:
        return current_pos[None, :, :], current_quat[None, :, :]
    prev_pos, prev_quat = previous
    return (
        np.stack([prev_pos, current_pos], axis=0),
        np.stack([prev_quat, current_quat], axis=0),
    )


def _store_persistent_joint_q(state: dict[str, Any], joint_q_row: Any, solver: Any) -> bool:
    import warp as wp

    row = np.asarray(joint_q_row, dtype=np.float32).reshape(-1)
    if row.size == 0 or not np.all(np.isfinite(row)):
        return False
    kwargs: dict[str, Any] = {"shape": (1, int(row.size)), "dtype": wp.float32}
    device = getattr(solver, "device", None)
    if device is not None:
        kwargs["device"] = device
    storage = wp.empty(**kwargs)
    storage.assign(row.reshape(1, -1))
    state["joint_q"] = storage
    return True


def _step_persistent_ik(
    state: dict[str, Any],
    ik_targets: Any,
    *,
    ik_iterations: int,
) -> np.ndarray:
    targets = np.asarray(ik_targets, dtype=np.float32)
    if targets.ndim != 3:
        raise ValueError("persistent IK targets must have shape (F, M, 7)")
    solver = state.get("solver")
    joint_q = state.get("joint_q")
    positions = state.get("positions") or ()
    rotations = state.get("rotations") or ()
    if solver is None or joint_q is None or len(positions) != targets.shape[1] or len(rotations) != targets.shape[1]:
        raise RuntimeError("live persistent IK is not initialized")
    vec3 = state.get("vec3")
    quat = state.get("quat")
    if vec3 is None or quat is None:
        import warp as wp

        vec3 = wp.vec3
        quat = wp.quat
        state["vec3"] = vec3
        state["quat"] = quat
    out = np.empty((targets.shape[0], int(np.asarray(joint_q.numpy()).reshape(-1).size)), dtype=np.float32)
    for frame in range(targets.shape[0]):
        for index in range(targets.shape[1]):
            positions[index].set_target_position(0, vec3(*targets[frame, index, 0:3]))
            rotations[index].set_target_rotation(0, quat(*targets[frame, index, 3:7]))
        solver.step(joint_q, joint_q, iterations=int(ik_iterations))
        out[frame] = np.asarray(joint_q.numpy(), dtype=np.float32).reshape(-1)
    return out


def _attach_live_persistent_ik(pipeline: Any) -> None:
    """Reuse the HHTools IK solver across live ``run()`` calls without editing HHTools.

    The first ``_solve_ik_sequence_inner`` still builds a solver and resets it.
    Later calls update targets on that same solver and ``step()`` only.
    """

    current = getattr(pipeline, "_solve_ik_sequence_inner", None)
    if current is None or getattr(current, "_live_persist_wrapper", False):
        return
    original = current
    state = _empty_live_ik_state()
    pipeline._live_persistent_ik = state

    def _capture_and_run(ik_targets: Any, **kwargs: Any) -> Any:
        import hhtools.retarget.newton_basic.pipeline as pipeline_mod

        real_cls = pipeline_mod.ik.IKSolver

        def _capturing_solver(*args: Any, **solver_kwargs: Any):
            solver = real_cls(*args, **solver_kwargs)
            state["solver"] = solver
            return solver

        pipeline_mod.ik.IKSolver = _capturing_solver
        try:
            out = original(ik_targets, **kwargs)
        except Exception:
            state.update(_empty_live_ik_state())
            raise
        finally:
            pipeline_mod.ik.IKSolver = real_cls
        solver = state.get("solver")
        out_arr = np.asarray(out)
        if solver is None or out_arr.size == 0:
            state.update(_empty_live_ik_state())
            return out
        positions, rotations = _split_ik_objectives(solver)
        mapped = int(np.asarray(ik_targets).shape[1])
        if len(positions) != mapped or len(rotations) != mapped:
            state.update(_empty_live_ik_state())
            return out
        state["positions"] = positions
        state["rotations"] = rotations
        if not _store_persistent_joint_q(state, out_arr[-1], solver):
            state.update(_empty_live_ik_state())
        return out

    def wrapped(ik_targets: Any, **kwargs: Any) -> Any:
        if state.get("solver") is None:
            return _capture_and_run(ik_targets, **kwargs)
        try:
            return _step_persistent_ik(
                state,
                ik_targets,
                ik_iterations=int(getattr(getattr(pipeline, "config", None), "ik_iterations", 24)),
            )
        except Exception:
            state.update(_empty_live_ik_state())
            return _capture_and_run(ik_targets, **kwargs)

    wrapped._live_persist_wrapper = True
    pipeline._solve_ik_sequence_inner = wrapped


def _parse_joint_names(raw: str | None) -> tuple[str, ...]:
    if raw is None or not str(raw).strip():
        return RP1_24DOF_JOINT_NAMES
    names = tuple(part.strip() for part in str(raw).split(",") if part.strip())
    if names == RP1_24DOF_JOINT_NAMES:
        return RP1_24DOF_JOINT_NAMES
    if names == RP1_28DOF_JOINT_NAMES:
        return RP1_28DOF_JOINT_NAMES
    raise ValueError(f"unsupported RP1 output joint order: {names!r}")


def _robot_dof_names(robot_model: Any) -> list[str]:
    names = getattr(robot_model, "dof_names", None)
    if callable(names):
        names = names()
    if names is None:
        return []
    return [str(name) for name in names]


def _scaled_pico(preview: Any) -> tuple[list[str], list[list[float]], list[list[float]]]:
    names = tuple(getattr(preview, "joint_names", ()) or ())
    transforms = getattr(preview, "transforms", None) if preview is not None else None
    positions = [[0.0, 0.0, 0.0] for _ in PICO_JOINT_NAMES]
    quaternions = [[1.0, 0.0, 0.0, 0.0] for _ in PICO_JOINT_NAMES]
    filled = [False] * len(PICO_JOINT_NAMES)
    pico_index = {name: index for index, name in enumerate(PICO_JOINT_NAMES)}
    if transforms is not None:
        array = np.asarray(transforms, dtype=np.float64)
        if array.ndim == 3:
            array = array[-1]
        for name, row in zip(names, array):
            pico = CANONICAL_TO_PICO.get(str(name))
            if pico is None or row.shape[-1] < 7 or not np.all(np.isfinite(row[:7])):
                continue
            index = pico_index[pico]
            positions[index] = [float(row[0]), float(row[1]), float(row[2])]
            quaternions[index] = _xyzw_to_wxyz(row[3:7])
            filled[index] = True
    # Sparse visualization must contain only poses produced by the scaler.
    out_pos = [positions[index] for index, flag in enumerate(filled) if flag]
    out_quat = [quaternions[index] for index, flag in enumerate(filled) if flag]
    out_names = [PICO_JOINT_NAMES[index] for index, flag in enumerate(filled) if flag]
    return out_names, out_pos, out_quat


def _build_live_scaler_config(calibration, model, motion, *, human_height: float, rest_pose: str):
    """Build the live scaler. Default rest is bind T-pose, not motion frame 0."""

    from dataclasses import replace as dc_replace

    from hhtools.retarget.calibration.calibration import (
        _CANONICAL_HUMAN_HEIGHT_M,
        build_scaler_config_soma_style,
    )
    from hhtools.retarget.newton_basic.rest_pose import rest_pose_from_motion_bind
    from hhtools.robot.retarget_profile import (
        _active_joint_scale_overrides_for_model,
        _apply_root_trajectory_scale,
        build_scaler_config_for_robot,
    )

    if rest_pose == "frame0":
        return build_scaler_config_for_robot(
            calibration, model, motion, human_height=human_height,
        )

    rest = rest_pose_from_motion_bind(motion, source_tag="pico_live_bind_tpose")
    rest = dc_replace(
        rest,
        height_m=float(_CANONICAL_HUMAN_HEIGHT_M),
        source=f"{rest.source}+canonical_height={_CANONICAL_HUMAN_HEIGHT_M}m",
    )
    overrides = _active_joint_scale_overrides_for_model(
        model.preset, robot_model=model, calibration=calibration, motion=motion,
    )
    cfg = build_scaler_config_soma_style(
        calibration,
        model,
        rest,
        reference_motion=motion,
        joint_scale_overrides=overrides or None,
    )
    return _apply_root_trajectory_scale(cfg, model.preset)


def _live_post_ik_foot_overrides(args: argparse.Namespace) -> dict[str, bool]:
    """YAML/CLI overrides for live post-IK foot polish.

    HHTools ``robot.yaml`` defaults turn clip snap and anti-float on. A live
    2-frame window then treats the lowest airborne sole as the floor. Live
    defaults are off; enable them from teleop ``soma:`` YAML.
    ``foot_clamp_anti_penetration`` also gates ``post_ik_foot_clamps`` the
    same way the HHTools web toggle does.
    """

    anti_pen = bool(getattr(args, "foot_clamp_anti_penetration", False))
    return {
        "clip_floor_snap": bool(getattr(args, "clip_floor_snap", False)),
        "foot_clamp_anti_float": bool(getattr(args, "foot_clamp_anti_float", False)),
        "foot_clamp_anti_penetration": anti_pen,
        "post_ik_foot_clamps": anti_pen,
    }


def _load_pipeline(args: argparse.Namespace):
    from dataclasses import replace

    from hhtools.retarget.calibration import load_calibration, resolve_calibration_file
    from hhtools.retarget.newton_basic import NewtonBasicPipeline
    from hhtools.robot.loader import load_robot
    from hhtools.robot.registry import get as get_preset
    from hhtools.robot.retarget_profile import (
        build_feet_stabilizer_config,
        build_pipeline_config_for_preset,
    )

    preset = get_preset(args.robot)
    robot_model = load_robot(preset)
    calibration_path = Path(args.calibration).expanduser().resolve()
    if calibration_path.is_dir():
        resolved = resolve_calibration_file(calibration_path, args.calibration_reference)
        if resolved is None:
            raise FileNotFoundError(
                f"no retarget calibration for reference {args.calibration_reference!r} in {calibration_path}"
            )
        calibration_path = Path(resolved)
    calibration = load_calibration(calibration_path)
    pipeline_cfg = build_pipeline_config_for_preset(
        preset,
        args.calibration_reference,
        ik_iterations=int(args.ik_iterations),
        foot_clamp_anti_penetration=bool(getattr(args, "foot_clamp_anti_penetration", False)),
    )
    pipeline_cfg = replace(
        pipeline_cfg,
        apply_feet_stabilizer=bool(args.apply_feet_stabilizer) or pipeline_cfg.apply_feet_stabilizer,
        num_initialization_frames=0,
        num_stabilization_frames=0,
        **_live_post_ik_foot_overrides(args),
    )
    if not args.apply_feet_stabilizer:
        pipeline_cfg = replace(pipeline_cfg, apply_feet_stabilizer=False)
    feet_config = None
    if pipeline_cfg.apply_feet_stabilizer:
        feet_config = build_feet_stabilizer_config(
            preset, args.calibration_reference, model=robot_model
        )
    return robot_model, calibration, pipeline_cfg, feet_config, _build_live_scaler_config


class LiveSession:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        (
            self.robot_model,
            self.calibration,
            self.pipeline_cfg,
            self.feet_config,
            self._build_scaler_config,
        ) = _load_pipeline(args)
        self.pipeline = None
        self._previous = None
        self._previous_joint_q = None
        self._reset = True
        self.output_joint_names = _parse_joint_names(getattr(args, "joint_names", None))

    def reset(self) -> None:
        self._previous = None
        self._previous_joint_q = None
        self._reset = True
        if self.pipeline is not None:
            _clear_live_persistent_ik(self.pipeline)

    def retarget(self, positions: Any, quaternions_wxyz: Any) -> dict[str, Any]:
        current_pos, current_quat = _canonical_arrays(positions, quaternions_wxyz)
        persist = bool(getattr(self.args, "persist_ik_solver", True))
        stacked_pos, stacked_quat = _stack_live_source_frames(
            current_pos,
            current_quat,
            self._previous,
            reset=bool(self._reset or self._previous is None),
            warmup_frames=int(self.args.warmup_frames),
            persist_ik_solver=persist,
        )
        motion = _build_motion(stacked_pos, stacked_quat, framerate=self.args.framerate)
        if self.pipeline is None:
            scaler_cfg = self._build_scaler_config(
                self.calibration,
                self.robot_model,
                motion,
                human_height=float(self.args.human_height),
                rest_pose=_parse_rest_pose(getattr(self.args, "rest_pose", "bind")),
            )
            from hhtools.retarget.newton_basic import NewtonBasicPipeline

            self.pipeline = NewtonBasicPipeline(
                self.robot_model,
                scaler_config=scaler_cfg,
                feet_stabilizer_config=self.feet_config,
                pipeline_config=self.pipeline_cfg,
                human_height=float(self.args.human_height),
                configure_warp=True,
            )
            if persist:
                _attach_live_persistent_ik(self.pipeline)
        if (
            bool(getattr(self.args, "warm_start_q", True))
            and not self._reset
            and self._previous_joint_q is not None
        ):
            _seed_model_joint_q(self.pipeline, self._previous_joint_q)
        result = self.pipeline.run(motion)
        try:
            preview = self.pipeline.scale_only(motion)
        except Exception:
            preview = None
        joint_q = np.asarray(result.joint_q, dtype=np.float64)
        if joint_q.ndim != 2 or joint_q.shape[0] < 1:
            raise ValueError("HHTools returned an empty joint_q")
        qpos = _remap_qpos(
            joint_q[-1],
            tuple(result.dof_names),
            output_joint_names=self.output_joint_names,
        )
        scaled_names, scaled_pos, scaled_quat = _scaled_pico(preview)
        self._previous = (current_pos, current_quat)
        self._previous_joint_q = np.asarray(joint_q[-1], dtype=np.float32).copy()
        self._reset = False
        return {
            "qpos": qpos,
            "scaled_names": scaled_names,
            "scaled_positions": scaled_pos,
            "scaled_quaternions_wxyz": scaled_quat,
            "dof_names": list(result.dof_names),
        }


def main(argv: list[str] | None = None) -> int:
    # Stay in the teleop process group so emergency SIGQUIT still kills us, but
    # ignore SIGINT. Otherwise Ctrl-C hits this CUDA/Newton process and the
    # parent then hangs in XRobot sdk.close().
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parser = argparse.ArgumentParser(description="HHTools live RP1 retarget worker")
    parser.add_argument("--robot", required=True)
    parser.add_argument("--calibration", required=True)
    parser.add_argument("--calibration-reference", default="pico")
    parser.add_argument("--human-height", type=float, default=1.75)
    parser.add_argument("--framerate", type=float, default=50.0)
    parser.add_argument("--ik-iterations", type=int, default=24)
    parser.add_argument("--warmup-frames", type=int, default=8)
    parser.add_argument(
        "--rest-pose",
        default="bind",
        choices=list(_REST_POSES),
        help="live source rest: bind T-pose (default) or first incoming frame",
    )
    parser.add_argument("--apply-feet-stabilizer", action="store_true")
    parser.add_argument(
        "--clip-floor-snap",
        action="store_true",
        help="snap the 2-frame live clip so the lowest sole sits on z=0",
    )
    parser.add_argument(
        "--foot-clamp-anti-float",
        action="store_true",
        help="push the root down when an ankle is above rest height",
    )
    parser.add_argument(
        "--foot-clamp-anti-penetration",
        action="store_true",
        help="lift the root when a sole is below the floor (also enables post-IK foot polish)",
    )
    parser.add_argument(
        "--persist-ik-solver",
        dest="persist_ik_solver",
        action="store_true",
        help="reuse the Newton IK solver across live ticks and skip reset",
    )
    parser.add_argument(
        "--no-persist-ik-solver",
        dest="persist_ik_solver",
        action="store_false",
        help="rebuild and reset the IK solver on every live run()",
    )
    parser.set_defaults(persist_ik_solver=True)
    parser.add_argument(
        "--no-warm-start-q",
        dest="warm_start_q",
        action="store_false",
        help="seed each live IK solve from URDF rest instead of the last q",
    )
    parser.add_argument(
        "--joint-names",
        default=",".join(RP1_24DOF_JOINT_NAMES),
        help="comma-separated RP1 output joint order (24 or 28 DoF)",
    )
    args = parser.parse_args(argv)

    _redirect_library_stdout()
    try:
        session = LiveSession(args)
    except Exception as exc:
        _emit({"type": "error", "message": f"failed to start HHTools worker: {exc}"})
        traceback.print_exc(file=sys.stderr)
        return 1

    _emit({"type": "ready", "dof_names": _robot_dof_names(session.robot_model)})
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            _emit({"type": "error", "message": f"invalid JSON: {exc}"})
            continue
        kind = str(message.get("type", ""))
        seq = message.get("seq")
        if kind == "shutdown":
            return 0
        if kind == "reset":
            session.reset()
            _emit({"type": "ack", "seq": seq, "reset": True})
            continue
        if kind != "retarget":
            _emit({"type": "error", "seq": seq, "message": f"unsupported message type {kind!r}"})
            continue
        if bool(message.get("reset")):
            session.reset()
        try:
            result = session.retarget(message.get("positions"), message.get("quaternions_wxyz"))
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            _emit({"type": "error", "seq": seq, "message": str(exc)})
            continue
        _emit({"type": "result", "seq": seq, **result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
