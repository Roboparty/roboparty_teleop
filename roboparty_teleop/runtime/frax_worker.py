#!/usr/bin/env python3
"""Standalone FRAX live retarget worker.

This file runs under a Python >= 3.11 interpreter with ``frax[ik]`` installed
(see ``scripts/setup_frax_env.sh``) and must not import ``roboparty_teleop``.
The teleop process talks to it with one JSON object per line on stdin/stdout,
using the same messages as the HHTools worker (ready / retarget / result /
reset / error / shutdown).

Targets are built exactly like GMR's ``update_targets`` from the same IK JSON
(scale table, rotation and position offsets), so FRAX only replaces the
solver: each tick takes one differential-IK QP step (ElastiQP), with joint
limits, the floor and self-collision written as control barrier functions.
Only the first frame after a reset is iterated to convergence.

Module-level imports are limited to the standard library and NumPy so the
target mapping can be unit-tested without JAX.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np


PICO_JOINT_NAMES = (
    "Pelvis", "Left_Hip", "Right_Hip", "Spine1", "Left_Knee", "Right_Knee",
    "Spine2", "Left_Ankle", "Right_Ankle", "Spine3", "Left_Foot", "Right_Foot",
    "Neck", "Left_Collar", "Right_Collar", "Head", "Left_Shoulder", "Right_Shoulder",
    "Left_Elbow", "Right_Elbow", "Left_Wrist", "Right_Wrist", "Left_Hand", "Right_Hand",
)

DEFAULT_OPTIONS: dict[str, Any] = {
    "human_height": 1.75,
    "rate_hz": 50.0,
    # GMR solves table1 then table2 each frame; one QP per tick uses one table.
    "ik_table": "ik_match_table2",
    "tracking_gain": None,  # 1/s; None = rate_hz, a full Gauss-Newton step per tick
    "iterations": 1,  # QP steps per tick
    # Tikhonov regularization on joint velocities, in mink damping units
    # (with gain * dt = 1 the value is the same in velocity and delta-q form).
    # GMR uses 0.5 but iterates to convergence every frame; with one step per
    # tick, 5.0 cut joint-acceleration RMS on noisy PICO-like input by ~20%
    # for ~0.1 deg of extra lag (scripts/compare_body_retargeters.py).
    "regularization": 5.0,
    # Heavier on the shoulders, against the singularity with the arm out to
    # the side: >= (rotation weight / 2)^2 keeps a step from overshooting
    "shoulder_regularization": 50.0,
    "wrist_regularization": 10.0,
    "lm_damping": 0.0,  # Levenberg-Marquardt damping per unit of task cost
    "joint_limit_gain": 25.0,  # 1/s, CBF approach rate to position limits
    "velocity_limits": True,  # cap joint speed at the URDF <limit velocity>
    # Floor CBF on the collision spheres: "auto" = level of the lowest sphere
    # after the first converged frame (operator standing), a number = height
    # in the target frame (m), or "none"
    "floor": "auto",
    "floor_margin": 0.0,
    "floor_links": None,  # None = every link with spheres
    "floor_rows": 16,  # lowest spheres kept per step
    "floor_gain": None,  # None = tracking gain
    "self_collision": True,
    "self_collision_rows": 32,  # closest sphere pairs kept per step
    "self_collision_gain": 25.0,
    "self_collision_margin": 0.0,
    "posture_weight": 0.0,  # weight pulling joints toward zero (0 = off)
    "converge_iters": 200,  # first frame after a reset
    "converge_tol": 1e-3,
    "nominal_base_height": 0.78,
    "compilation_cache": str(Path.home() / ".cache" / "roboparty_teleop" / "frax_jax"),
}


def configure_cpu_environment() -> None:
    """frax's recommended single-threaded CPU settings, set before JAX loads."""

    os.environ.setdefault("JAX_PLATFORMS", "cpu")
    os.environ.setdefault("JAX_ENABLE_X64", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    flags = os.environ.get("XLA_FLAGS", "")
    for flag in (
        "--xla_cpu_multi_thread_eigen=false",
        "--xla_cpu_scheduler_type=CPU_SCHEDULER_TYPE_MEMORY_OPTIMIZED",
    ):
        if flag.split("=")[0] not in flags:
            flags = f"{flags} {flag}".strip()
    os.environ["XLA_FLAGS"] = flags


# ---------------------------------------------------------------------------
# Quaternion helpers (wxyz), NumPy only
# ---------------------------------------------------------------------------


def _quat_normalize(q: Sequence[float]) -> np.ndarray:
    q = np.asarray(q, dtype=np.float64).reshape(4)
    norm = float(np.linalg.norm(q))
    if not np.isfinite(norm) or norm < 1e-8:
        raise ValueError("quaternion must be finite and non-zero")
    return q / norm


def _quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array(
        (
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        )
    )


def _quat_to_rmat(q: np.ndarray) -> np.ndarray:
    w, x, y, z = _quat_normalize(q)
    return np.array(
        (
            (1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
            (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
            (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)),
        )
    )


def _rmat_to_quat(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float64).reshape(3, 3)
    trace = float(np.trace(m))
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = (0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s)
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        q = ((m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s)
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        q = ((m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s)
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        q = ((m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s)
    q = _quat_normalize(q)
    return q if q[0] >= 0.0 else -q


# ---------------------------------------------------------------------------
# GMR-compatible targets
# ---------------------------------------------------------------------------


class GMRTargetMapper:
    """GMR's ``update_targets`` for one frame, driven by the same IK JSON.

    Positions scale about the human root (root by its own factor, the others
    relative to it), each body then gets its rotation offset and a position
    offset in the offset frame. Like GMR, the offsets come from
    ``ik_match_table1``; the selected table only sets the task weights.
    """

    def __init__(
        self,
        ik_config: Mapping[str, Any],
        *,
        human_height: float | None,
        table: str = "ik_match_table2",
    ) -> None:
        if table not in ("ik_match_table1", "ik_match_table2"):
            raise ValueError(f"ik_table must be ik_match_table1 or ik_match_table2, got {table!r}")
        self.human_root = str(ik_config["human_root_name"])
        self.robot_root = str(ik_config["robot_root_name"])
        ratio = 1.0
        if human_height is not None:
            ratio = float(human_height) / float(ik_config["human_height_assumption"])
        self.scale = {str(k): float(v) * ratio for k, v in ik_config["human_scale_table"].items()}
        if self.human_root not in self.scale:
            raise ValueError(f"human_scale_table must contain the root {self.human_root!r}")
        ground = np.array((0.0, 0.0, float(ik_config.get("ground_height", 0.0))))
        self.pos_offsets: dict[str, np.ndarray] = {}
        self.rot_offsets: dict[str, np.ndarray] = {}
        for source in ("ik_match_table1", table):
            for _link, entry in (ik_config.get(source) or {}).items():
                body, pos_w, rot_w, pos_offset, rot_offset = entry
                if (pos_w == 0 and rot_w == 0) or str(body) in self.rot_offsets:
                    continue
                self.pos_offsets[str(body)] = np.asarray(pos_offset, dtype=np.float64) - ground
                self.rot_offsets[str(body)] = _quat_normalize(rot_offset)
        self.links: list[str] = []
        self.bodies: list[str] = []
        pos_weights, rot_weights = [], []
        for link, entry in (ik_config.get(table) or {}).items():
            body, pos_w, rot_w, _pos_offset, _rot_offset = entry
            if pos_w == 0 and rot_w == 0:
                continue
            if str(body) not in self.scale:
                raise ValueError(f"{table} body {body!r} is missing from human_scale_table")
            self.links.append(str(link))
            self.bodies.append(str(body))
            pos_weights.append(float(pos_w))
            rot_weights.append(float(rot_w))
        if not self.links:
            raise ValueError(f"{table} has no task with a non-zero weight")
        self.pos_weights = np.asarray(pos_weights)
        self.rot_weights = np.asarray(rot_weights)

    def scaled_poses(self, poses: Mapping[str, Sequence[Any]]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """GMR's ``scaled_human_data``: scaled and offset poses of the table bodies."""

        if self.human_root not in poses:
            raise ValueError(f"body data is missing the root {self.human_root!r}")
        root_pos = np.asarray(poses[self.human_root][0], dtype=np.float64).reshape(3)
        root_quat = _quat_normalize(poses[self.human_root][1])
        scaled_root = self.scale[self.human_root] * root_pos
        scaled = {self.human_root: (scaled_root, root_quat)}
        for body, factor in self.scale.items():
            if body == self.human_root or body not in poses:
                continue
            position = np.asarray(poses[body][0], dtype=np.float64).reshape(3)
            scaled[body] = ((position - root_pos) * factor + scaled_root, _quat_normalize(poses[body][1]))
        result = {}
        for body, (position, quaternion) in scaled.items():
            offset = self.rot_offsets.get(body)
            if offset is not None:
                quaternion = _quat_normalize(_quat_mul(quaternion, offset))
                position = position + _quat_to_rmat(quaternion) @ self.pos_offsets[body]
            result[body] = (position, quaternion)
        missing = [body for body in self.bodies if body not in result]
        if missing:
            raise ValueError(f"body data is missing {missing}")
        return result

    def targets(self, poses: Mapping[str, Sequence[Any]]) -> tuple[np.ndarray, np.ndarray, dict]:
        """Task targets in ``self.links`` order: positions (n, 3), rotations (n, 3, 3)."""

        scaled = self.scaled_poses(poses)
        positions = np.stack([scaled[body][0] for body in self.bodies])
        rotations = np.stack([_quat_to_rmat(scaled[body][1]) for body in self.bodies])
        return positions, rotations, scaled


def pico_pose_dict(positions: Any, quaternions_wxyz: Any) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    pos = np.asarray(positions, dtype=np.float64).reshape(len(PICO_JOINT_NAMES), 3)
    quat = np.asarray(quaternions_wxyz, dtype=np.float64).reshape(len(PICO_JOINT_NAMES), 4)
    if not (np.all(np.isfinite(pos)) and np.all(np.isfinite(quat))):
        raise ValueError("body poses contain a non-finite value")
    return {name: (pos[i], quat[i]) for i, name in enumerate(PICO_JOINT_NAMES)}


# ---------------------------------------------------------------------------
# Robot description
# ---------------------------------------------------------------------------


def urdf_structure(urdf: str | Path) -> tuple[str, dict[str, str]]:
    """Root link and ``{joint: child link}`` for the URDF's moving joints."""

    root = ET.parse(str(urdf)).getroot()
    children = {}
    child_links = set()
    for joint in root.findall("joint"):
        child = joint.find("child")
        if child is None:
            continue
        child_links.add(child.get("link"))
        if joint.get("type") != "fixed":
            children[str(joint.get("name"))] = str(child.get("link"))
    roots = [link.get("name") for link in root.findall("link") if link.get("name") not in child_links]
    if len(roots) != 1:
        raise ValueError(f"URDF must have exactly one root link, found {roots}")
    return str(roots[0]), children


def _dynamic_floor_class() -> type:
    """``FloorConstraint`` whose height comes from ``ref["floor_z"]``.

    The parent keeps every sphere above z = margin. Shifting h by the floor
    height keeps the top-k selection unchanged (all rows move together).
    """

    import jax
    from frax.ik import FloorConstraint

    @jax.tree_util.register_static
    class DynamicFloorConstraint(FloorConstraint):
        def rows(self, q, ref):
            G, h = super().rows(q, ref)
            return G, h - self.gain * ref["floor_z"]

    return DynamicFloorConstraint


# Floor height used before "auto" calibration: far below, so the rows are slack.
_UNCALIBRATED_FLOOR_Z = -1000.0


class FraxRetargetSession:
    """One live retarget session: robot model, solver, and continuity state."""

    def __init__(self, options: Mapping[str, Any]) -> None:
        unknown = set(options) - set(DEFAULT_OPTIONS) - {"urdf", "ik_config", "spheres", "joint_names"}
        if unknown:
            raise ValueError(f"unknown frax options: {sorted(unknown)}")
        opts = {**DEFAULT_OPTIONS, **{k: v for k, v in options.items() if v is not None}}
        for key in ("urdf", "ik_config", "spheres", "joint_names"):
            if not opts.get(key):
                raise ValueError(f"frax worker requires {key}")
        self.options = opts
        configure_cpu_environment()
        import jax
        import jax.numpy as jnp
        import yaml

        jax.config.update("jax_enable_x64", True)
        if opts["compilation_cache"]:
            cache = Path(str(opts["compilation_cache"])).expanduser()
            cache.mkdir(parents=True, exist_ok=True)
            jax.config.update("jax_compilation_cache_dir", str(cache))
            jax.config.update("jax_persistent_cache_min_compile_time_secs", 0.5)
        from frax.core.robot import Robot
        from frax.ik import DiffIKSolver, FrameTask, JointLimits, JointTask, SelfCollisionConstraint
        from frax.utils.collision_utils import bubblify_to_mine, link_pairs_to_sc_data

        self._jnp = jnp
        self.rate_hz = float(opts["rate_hz"])
        if self.rate_hz <= 0:
            raise ValueError("rate_hz must be positive")
        self.dt = 1.0 / self.rate_hz
        gain = float(opts["tracking_gain"] or self.rate_hz)
        with open(opts["ik_config"], "r", encoding="utf-8") as stream:
            ik_config = json.load(stream)
        self.mapper = GMRTargetMapper(ik_config, human_height=float(opts["human_height"]), table=str(opts["ik_table"]))
        joint_names = tuple(str(name) for name in opts["joint_names"])
        root_link, children = urdf_structure(opts["urdf"])
        if set(children) != set(joint_names):
            raise ValueError(
                "frax joint_names must list every moving URDF joint: "
                f"missing {sorted(set(children) - set(joint_names))}, unknown {sorted(set(joint_names) - set(children))}"
            )
        child_map = {joint: children[joint] for joint in joint_names}
        spheres_path = str(opts["spheres"])
        with open(spheres_path, "r", encoding="utf-8") as stream:
            sphere_doc = yaml.safe_load(stream) or {}
        pairs = []
        if opts["self_collision"]:
            pairs = [tuple(pair) for pair in sphere_doc.get("self_collision_link_pairs") or ()]
        collision = bubblify_to_mine(
            spheres_path,
            child_map,
            root_link_name=root_link,
            add_floating_base=True,
            sc_data=link_pairs_to_sc_data(spheres_path, pairs) if pairs else None,
            verbose=False,
        )
        default_q = np.zeros(7 + len(joint_names))
        default_q[2] = float(opts["nominal_base_height"])
        default_q[3] = 1.0
        robot = Robot(
            str(opts["urdf"]),
            collision_data=collision,
            joint_ordering=list(joint_names),
            floating_base="quaternion",
            default_configuration=default_q,
        )
        if tuple(robot.joint_names[robot.nv_floating:]) != joint_names:
            raise ValueError("frax robot joint order does not match joint_names")
        self.robot = robot
        self.joint_names = joint_names

        link_to_joint = {child: joint for joint, child in child_map.items()}
        link_to_joint[root_link] = "yaw_joint"  # the floating base's frame
        unknown_links = [link for link in self.mapper.links if link not in link_to_joint]
        if unknown_links:
            raise ValueError(f"IK table links are not in the URDF: {unknown_links}")
        frames = [robot.joint_name_to_index[link_to_joint[link]] for link in self.mapper.links]
        self._frames = np.asarray(frames)
        self._base_task = self.mapper.links.index(root_link) if root_link in self.mapper.links else None
        tasks = [
            FrameTask(
                robot,
                frames,
                gain_pos=gain,
                gain_rot=gain,
                weight_pos=self.mapper.pos_weights,
                weight_rot=self.mapper.rot_weights,
            )
        ]
        actuated = np.arange(robot.nv_floating, robot.nv)
        if float(opts["posture_weight"]) > 0:
            tasks.append(JointTask(robot, actuated, "posture", gain, float(opts["posture_weight"])))
        velocity_limit = "robot" if opts["velocity_limits"] else None
        constraints: list[Any] = [
            JointLimits(robot, v_max=velocity_limit, v_min=velocity_limit, gain=float(opts["joint_limit_gain"]))
        ]
        self.floor_mode = str(opts["floor"]).strip().lower()
        self._floor_idxs = np.zeros(0, dtype=int)
        self.floor_z: float | None = None
        if self.floor_mode not in ("none", "false", "off"):
            parents = np.asarray(robot.flat_collision_parent_idxs)
            if opts["floor_links"]:
                wanted = {robot.joint_name_to_index[link_to_joint[link]] for link in opts["floor_links"]}
                self._floor_idxs = np.flatnonzero(np.isin(parents, sorted(wanted)))
            else:
                self._floor_idxs = np.arange(len(parents))
            if len(self._floor_idxs) == 0:
                raise ValueError("floor constraint has no collision spheres")
            if self.floor_mode != "auto":
                self.floor_z = float(opts["floor"])
            constraints.append(
                _dynamic_floor_class()(
                    robot,
                    sphere_idxs=self._floor_idxs,
                    max_rows=int(opts["floor_rows"]),
                    gain=float(opts["floor_gain"] or gain),
                    margin=float(opts["floor_margin"]),
                )
            )
        if pairs:
            constraints.append(
                SelfCollisionConstraint(
                    robot,
                    max_rows=int(opts["self_collision_rows"]),
                    gain=float(opts["self_collision_gain"]),
                    margin=float(opts["self_collision_margin"]),
                )
            )
        regularization = np.full(robot.nv, float(opts["regularization"]))
        for name in joint_names:
            index = robot.joint_name_to_index[name]
            if "shoulder" in name:
                regularization[index] = float(opts["shoulder_regularization"])
            elif "wrist" in name:
                regularization[index] = float(opts["wrist_regularization"])
        solver = DiffIKSolver(
            robot,
            tasks,
            constraints,
            regularization=regularization,
            damping=float(opts["lm_damping"]),
        )
        self.solver = solver
        self.num_sc_pairs = len(robot.sc_pairs)

        iterations = max(1, int(opts["iterations"]))
        converge_iters = int(opts["converge_iters"])
        converge_tol = float(opts["converge_tol"])
        converge_dt = 1.0 / float(solver.max_gain)
        dt = self.dt
        radii = jnp.asarray(robot.flat_collision_radii)

        def init_fn(q0, ref):
            state, iters = solver.converge(solver.init(q0), ref, converge_iters, converge_dt, converge_tol)
            return state, iters

        def step_fn(state, ref):
            info = None
            for _ in range(iterations):
                state, _v, info = solver.step(state, ref, dt)
            return state, info

        def sphere_bottoms(q):
            return robot.link_collision_positions(q)[:, 2] - radii

        self._init = jax.jit(init_fn)
        self._step = jax.jit(step_fn)
        self._sphere_bottoms = jax.jit(sphere_bottoms)
        self._frame_poses = jax.jit(lambda q: robot.joint_to_world_transforms(q)[self._frames])
        self._state = None
        self._last_q: np.ndarray | None = None
        self._last_root_quat: np.ndarray | None = None
        self._posture = np.zeros(len(actuated))
        self.compile_s = self._warm_up(default_q)

    def _ref(self, positions: np.ndarray, rotations: np.ndarray) -> dict[str, Any]:
        jnp = self._jnp
        floor_z = _UNCALIBRATED_FLOOR_Z if self.floor_z is None else self.floor_z
        return {
            "frame_pos": jnp.asarray(positions, dtype=jnp.float64),
            "frame_rmat": jnp.asarray(rotations, dtype=jnp.float64),
            "floor_z": jnp.asarray(floor_z, dtype=jnp.float64),
            "posture": jnp.asarray(self._posture, dtype=jnp.float64),
        }

    def _warm_up(self, q: np.ndarray) -> float:
        """Compile init and step on targets taken from the default pose."""

        started = time.perf_counter()
        transforms = np.asarray(self._frame_poses(self._jnp.asarray(q)))
        ref = self._ref(transforms[:, :3, 3], transforms[:, :3, :3])
        state, _iters = self._init(self._jnp.asarray(q), ref)
        state, _info = self._step(state, ref)
        np.asarray(state.q)
        np.asarray(self._sphere_bottoms(state.q))
        return time.perf_counter() - started

    def reset(self) -> None:
        """Forget continuity; the next frame converges again (floor stays calibrated)."""

        self._state = None

    def _initial_q(self, positions: np.ndarray, rotations: np.ndarray) -> np.ndarray:
        """Last joints (or the default pose), with the base moved onto its target."""

        source = self._last_q if self._last_q is not None else self.robot.default_configuration
        q = np.array(source, dtype=np.float64)
        if self._base_task is not None:
            q[:3] = positions[self._base_task]
            q[3:7] = _rmat_to_quat(rotations[self._base_task])
        return q

    def retarget(self, positions: Any, quaternions_wxyz: Any) -> dict[str, Any]:
        poses = pico_pose_dict(positions, quaternions_wxyz)
        target_pos, target_rot, scaled = self.mapper.targets(poses)
        started = time.perf_counter()
        converge_iters = qp_iters = None
        if self._state is None:
            q0 = self._initial_q(target_pos, target_rot)
            state, iters = self._init(self._jnp.asarray(q0), self._ref(target_pos, target_rot))
            converge_iters = int(iters)
            if self.floor_mode == "auto" and self.floor_z is None:
                bottoms = np.asarray(self._sphere_bottoms(state.q))[self._floor_idxs]
                self.floor_z = float(np.min(bottoms))
        else:
            state, info = self._step(self._state, self._ref(target_pos, target_rot))
            qp_iters = int(info.qp_iters)
        q = np.asarray(state.q, dtype=np.float64)
        solve_ms = (time.perf_counter() - started) * 1000.0
        if not np.all(np.isfinite(q)):
            self._state = None
            raise FloatingPointError("frax returned a non-finite configuration; continuity was reset")
        self._state = state
        self._last_q = q.copy()
        qpos = q.copy()
        qpos[3:7] = _quat_normalize(qpos[3:7])
        # A reset re-seeds the base quaternion with w >= 0; keep the emitted
        # sign continuous so downstream quaternion differences do not jump.
        if self._last_root_quat is not None and float(np.dot(qpos[3:7], self._last_root_quat)) < 0.0:
            qpos[3:7] = -qpos[3:7]
        self._last_root_quat = qpos[3:7].copy()
        names = [name for name in PICO_JOINT_NAMES if name in scaled]
        return {
            "qpos": [float(v) for v in qpos],
            "scaled_names": names,
            "scaled_positions": [[float(v) for v in scaled[name][0]] for name in names],
            "scaled_quaternions_wxyz": [[float(v) for v in scaled[name][1]] for name in names],
            "solve_ms": float(solve_ms),
            "qp_iters": qp_iters,
            "converge_iters": converge_iters,
            "floor_z": self.floor_z,
        }


def main(argv: list[str] | None = None) -> int:
    # Ctrl-C belongs to the teleop process; it closes this worker on exit.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parser = argparse.ArgumentParser(description="FRAX live RP1 retarget worker")
    parser.add_argument("--config-json", required=True, help="worker options as one JSON object")
    args = parser.parse_args(argv)

    protocol = sys.stdout
    sys.stdout = sys.stderr  # keep library prints off the JSON-line channel

    def emit(payload: dict[str, Any]) -> None:
        protocol.write(json.dumps(payload, separators=(",", ":")) + "\n")
        protocol.flush()

    try:
        options = json.loads(args.config_json)
        if not isinstance(options, dict):
            raise ValueError("--config-json must be a JSON object")
        session = FraxRetargetSession(options)
    except Exception as exc:
        emit({"type": "error", "message": f"failed to start FRAX worker: {exc}"})
        traceback.print_exc(file=sys.stderr)
        return 1

    emit(
        {
            "type": "ready",
            "dof_names": list(session.joint_names),
            "compile_s": round(session.compile_s, 3),
            "tasks": list(session.mapper.links),
            "num_spheres": int(len(session.robot.flat_collision_radii)),
            "self_collision_pairs": int(session.num_sc_pairs),
            "floor": session.floor_mode,
        }
    )
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            emit({"type": "error", "message": f"invalid JSON: {exc}"})
            continue
        kind = str(message.get("type", ""))
        seq = message.get("seq")
        if kind == "shutdown":
            return 0
        if kind == "reset":
            session.reset()
            emit({"type": "ack", "seq": seq, "reset": True})
            continue
        if kind != "retarget":
            emit({"type": "error", "seq": seq, "message": f"unsupported message type {kind!r}"})
            continue
        if bool(message.get("reset")):
            session.reset()
        try:
            result = session.retarget(message.get("positions"), message.get("quaternions_wxyz"))
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            emit({"type": "error", "seq": seq, "message": str(exc)})
            continue
        emit({"type": "result", "seq": seq, **result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
