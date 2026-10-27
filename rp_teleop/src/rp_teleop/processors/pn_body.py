"""PN geometry ported from roboparty_pnlink/pn_rp1_calibration.py.

Targets are robot body frames, ready for IK without GMR source scaling or offsets.
"""

import math
import time
from typing import Mapping

import numpy as np

from .body import BodyOutput, body_poses


class PNBodyProcessor:
    def __init__(self, config, joint_names, *, timeout_ns):
        from .pn_solver import PNRetargeter
        self.solver = PNRetargeter(config["calibration"], model_path=config["robot_xml"])
        self.output = BodyOutput(self.solver.model, joint_names)
        self.minimum_period_ns = int(1e9 / config["solve_hz"])
        self.root_z_offset_m = config["root_z_offset_m"]
        self.timeout_ns = timeout_ns
        self.generation = None
        self._last_dispatch_ns = self._last_received_ns = self._last_source_ns = None

    def process(self, prepared, *, now_ns=None):
        frame = prepared.frame
        now_ns = time.monotonic_ns() if now_ns is None else now_ns
        discontinuity = self._last_received_ns is not None and (
            not 0 <= frame.received_ns - self._last_received_ns <= self.timeout_ns
            or frame.source_ns < self._last_source_ns)
        if frame.generation != self.generation or discontinuity:
            self.solver.reset()
            self._last_dispatch_ns = None
            self.generation = frame.generation
        dt = .02 if self._last_dispatch_ns is None else min(.1, max(.001, (now_ns-self._last_dispatch_ns)/1e9))
        self._last_dispatch_ns = now_ns
        self._last_received_ns, self._last_source_ns = frame.received_ns, frame.source_ns
        qpos = self.solver.retarget(body_poses(prepared), dt=dt, source_time_s=frame.source_ns/1e9).copy()
        # Preserve the old bridge's output-only correction, outside solver history.
        qpos[2] += self.root_z_offset_m
        return self.output.candidate(prepared, qpos, self.solver.last_targets)

DEFAULT_TORSO_COMPENSATION = {"enabled": True, "pitch_limit_deg": 50.0}


def normalize_quaternion(quaternion):
    q = np.asarray(quaternion, dtype=np.float64)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError("quaternion must contain four finite wxyz values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError("zero quaternion is not a valid PN pose")
    return q / norm


def quat_multiply(lhs, rhs):
    aw, ax, ay, az = lhs
    bw, bx, by, bz = rhs
    return np.array([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ])


def rotate_vector(quaternion, vector):
    q = np.asarray(quaternion, dtype=np.float64)
    vector = np.asarray(vector, dtype=np.float64)
    cross = 2.0 * np.cross(q[1:], vector)
    return vector + q[0] * cross + np.cross(q[1:], cross)


class PNBodyAdapter:
    """Stateless PN geometry adapter; neither input frames nor config are mutated."""

    def __init__(self, config):
        self.calibration = config["source_calibration"]
        if self.calibration["schema_version"] != "pn-rp1-standard-tpose-v1":
            raise ValueError("unsupported PN-RP1 calibration schema")
        if self.calibration["robot_name"] != "rp1.3.2":
            raise ValueError("PN calibration requires the RP1.3.2 target model")
        self.required_joints = tuple(self.calibration["required_joints"])
        self.rules = tuple(self.calibration["position_rules"])
        self.frames = self.calibration["target_frames"]
        self.root_scale = float(self.calibration["root_position_scale"])
        self.source_root_ref = np.array(self.calibration["source_root_reference_position_m"])
        self.robot_root_ref = np.array(self.calibration["root_reference_position_m"])
        self.source_tpose = {name: [np.array(pose[0]), np.array(pose[1])]
                             for name, pose in self.calibration["source_tpose_world"].items()}
        self.torso_compensation = {
            **DEFAULT_TORSO_COMPENSATION, **config.get("torso_compensation", {})
        }
        if not isinstance(self.torso_compensation["enabled"], bool):
            raise ValueError("torso compensation enabled must be a boolean")
        limit = float(self.torso_compensation["pitch_limit_deg"])
        if not math.isfinite(limit) or not 0.0 < limit < 90.0:
            raise ValueError("torso compensation pitch limit must be between 0 and 90 degrees")
        self.torso_pitch_limit = math.radians(limit)
        # RP1 has waist roll/yaw, but no waist pitch. Rotate the virtual pelvis
        # about the midpoint of its mechanical hip pivots so pitching the
        # floating base does not also translate the planted leg targets.
        hip_pivots = [np.asarray(rule["reference_delta_m"], dtype=float)
                      for rule in self.rules
                      if rule["name"] in ("left_hip_pivot", "right_hip_pivot")]
        if len(hip_pivots) != 2:
            raise ValueError("PN calibration needs both mechanical hip pivots")
        self.hip_pivot_local = np.mean(hip_pivots, axis=0)

    def torso_compensation_angle(self, poses: Mapping):
        """Return missing waist pitch transferred to the virtual pelvis.

        Sagittal tilt is measured from Spine2's +Z axis in the Hips frame;
        pelvis yaw is retained. The standard identity T pose maps to zero.
        No recorded pose offset, state, or input mutation is involved.
        """
        hips = normalize_quaternion(poses["Hips"][1])
        torso = normalize_quaternion(poses["Spine2"][1])
        inverse_hips = hips * np.array([1.0, -1.0, -1.0, -1.0])
        torso_axis = rotate_vector(quat_multiply(inverse_hips, torso), [0.0, 0.0, 1.0])
        pitch = math.atan2(float(torso_axis[0]), float(torso_axis[2]))
        if not self.torso_compensation["enabled"]:
            return 0.0
        return float(np.clip(pitch, -self.torso_pitch_limit, self.torso_pitch_limit))

    def target_frames(self, poses: Mapping):
        missing = set(self.required_joints) - set(poses)
        if missing:
            raise ValueError(f"PN frame misses body joints: {sorted(missing)}")
        positions, rotations = {}, {}
        for name in self.required_joints:
            pose = poses[name]
            if len(pose) != 2:
                raise ValueError(f"PN {name} pose must be [xyz_m, quaternion_wxyz]")
            position = np.asarray(pose[0], dtype=np.float64)
            if position.shape != (3,) or not np.all(np.isfinite(position)):
                raise ValueError(f"PN {name} has an invalid world position")
            positions[name] = position
            rotations[name] = normalize_quaternion(pose[1])
        pitch = self.torso_compensation_angle(poses)
        hips_rotation = rotations["Hips"]
        virtual_rotation = normalize_quaternion(quat_multiply(
            hips_rotation, [math.cos(pitch / 2.0), 0.0, math.sin(pitch / 2.0), 0.0]
        ))
        root_correction = (rotate_vector(hips_rotation, self.hip_pivot_local)
                           - rotate_vector(virtual_rotation, self.hip_pivot_local))
        rotations["Hips"] = virtual_rotation
        mapped = {}
        for rule in self.rules:
            name, kind = rule["name"], rule["kind"]
            if kind == "root":
                mapped[name] = (self.robot_root_ref
                                + self.root_scale * (positions["Hips"] - self.source_root_ref)
                                + root_correction)
            elif kind == "offset":
                mapped[name] = mapped[rule["anchor"]] + rotate_vector(rotations[rule["driver"]], rule["reference_delta_m"])
            elif kind == "segment":
                delta = positions[rule["source_child"]] - positions[rule["source_parent"]]
                length = float(np.linalg.norm(delta))
                if length < 0.005:
                    raise ValueError(f"PN segment {rule['source_parent']} -> {rule['source_child']} is collapsed")
                mapped[name] = (mapped[rule["anchor"]] + rule["target_length_m"] * delta / length
                                + rotate_vector(rotations[rule["driver"]], rule["cad_residual_m"]))
            else:
                raise ValueError(f"unknown PN target position rule: {kind}")
        return {
            body: [mapped[frame["position_rule"]].copy(),
                   normalize_quaternion(quat_multiply(rotations[frame["source_joint"]], frame["orientation_offset_wxyz"]))]
            for body, frame in self.frames.items()
        }
