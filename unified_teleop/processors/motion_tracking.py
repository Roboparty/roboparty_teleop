# Adapted from the UFO RP1 XRobotRetargeter and its foot-height alignment.
# Original G1 source: https://github.com/Axellwppr/motion_tracking (sim2real)
# Commit: 0d5ba31e33397f3543d350d98b637e26d92f470a
# Companion RP1 mapping: assets/gmr/xrobot_to_rp1_motion_tracking.json.
# Its numeric parameters are preserved; wrist names match the existing RP1 model.
#
# MIT License
#
# Copyright (c) 2026 Axell
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""RP1 XRobotRetargeter scaling, two-stage IK and foot-height alignment."""

from __future__ import annotations

import json
from pathlib import Path

import mink
import mujoco
import numpy as np

from .rp1_fk import RP1_24DOF_JOINT_NAMES


class MotionTrackingRetargeter:
    """Original RP1 scaling, two-stage Mink IK and robot-foot height bootstrap.

    Input is the existing normalizer's right-handed XYZ / wxyz pose mapping.
    Human XY/yaw/height conditioning must be disabled in the shared processor.
    """

    def __init__(self, *, robot_xml, ik_config, actual_human_height=1.75,
                 target_robot="rp1_3_24dof", verbose=False):
        if target_robot != "rp1_3_24dof":
            raise ValueError("motion_tracking supports only rp1_3_24dof")
        self.model = mujoco.MjModel.from_xml_path(str(Path(robot_xml).expanduser()))
        self.model.opt.timestep = .005
        names = tuple(self.model.joint(i).name for i in range(self.model.njnt)
                      if self.model.jnt_type[i] != mujoco.mjtJoint.mjJNT_FREE)
        if names != RP1_24DOF_JOINT_NAMES or self.model.nq != 31 or self.model.nv != 30:
            raise ValueError("motion_tracking requires the canonical RP1 24-DoF model")
        cfg = json.loads(Path(ik_config).expanduser().read_text())
        if any(cfg.get(key) for key in ("joint_groups", "task_groups", "joint_limits", "upper_body_scale")):
            raise ValueError("motion_tracking RP1 does not support grouped IK or scale calibration")
        height, assumed_height = float(actual_human_height), float(cfg["human_height_assumption"])
        if not np.isfinite([height, assumed_height]).all() or min(height, assumed_height) <= 0:
            raise ValueError("human heights must be positive and finite")
        ratio = height / assumed_height
        self.human_scale_table = {name: float(scale) * ratio
                                  for name, scale in cfg["human_scale_table"].items()}
        self.human_body_names = tuple(self.human_scale_table)
        self._root = self.human_body_names.index(cfg["human_root_name"])
        self._other = np.array([i for i in range(len(self.human_body_names)) if i != self._root])
        self._scales = np.array(list(self.human_scale_table.values()), dtype=np.float64)
        if not np.isfinite(self._scales).all() or np.any(self._scales <= 0):
            raise ValueError("human scales must be positive and finite")
        self.configuration = mink.Configuration(self.model)
        self._limits = [mink.ConfigurationLimit(self.model),
                        mink.VelocityLimit(self.model, {name: 3 * np.pi for name in names})]
        self._tasks, self._indices, self._enabled = [], [], []
        offsets, rotations = {}, {}
        ground = float(cfg["ground_height"]) * np.array([0., 0., 1.])
        for stage in (1, 2):
            tasks, indices = [], []
            for robot_name, entry in cfg[f"ik_match_table{stage}"].items():
                human_name, pos_weight, rot_weight, pos_offset, rot_offset = entry
                if not np.isfinite([pos_weight, rot_weight]).all() or min(pos_weight, rot_weight) < 0:
                    raise ValueError("IK weights must be non-negative and finite")
                if pos_weight == rot_weight == 0:
                    continue
                robot_name = robot_name.replace("_wrist_link", "_wrist_roll_link")
                self.model.body(robot_name)
                tasks.append(mink.FrameTask(frame_name=robot_name, frame_type="body",
                    position_cost=pos_weight, orientation_cost=rot_weight, lm_damping=1))
                indices.append(self.human_body_names.index(human_name))
                if stage == 1:
                    offsets[human_name] = np.asarray(pos_offset, dtype=np.float64) - ground
                    rotations[human_name] = np.asarray(rot_offset, dtype=np.float64)
            self._tasks.append(tasks)
            self._indices.append(np.asarray(indices, dtype=np.int64))
            self._enabled.append(bool(cfg[f"use_ik_match_table{stage}"]))
        self._offsets = np.array([offsets[name] for name in self.human_body_names])
        self._rotations = np.array([rotations[name] for name in self.human_body_names])
        count = len(self.human_body_names)
        if (self._offsets.shape != (count, 3) or self._rotations.shape != (count, 4)
                or not np.isfinite(self._offsets).all() or not np.isfinite(self._rotations).all()
                or np.any(np.linalg.norm(self._rotations, axis=1) < 1e-8)):
            raise ValueError("invalid IK position/quaternion offsets")
        self._rotations /= np.linalg.norm(self._rotations, axis=1, keepdims=True)
        self._feet = [self.model.body(f"{side}_ankle_roll_link").id for side in ("left", "right")]
        self._height_samples = 0
        self._baseline_z = None
        self.scaled_human_data = None

    def retarget(self, human_data):
        pos = np.asarray([human_data[n][0] for n in self.human_body_names], dtype=np.float64)
        rot = np.asarray([human_data[n][1] for n in self.human_body_names], dtype=np.float64)
        count = len(self.human_body_names)
        if (pos.shape != (count, 3) or rot.shape != (count, 4)
                or not np.isfinite(pos).all() or not np.isfinite(rot).all()
                or np.any(np.linalg.norm(rot, axis=1) < 1e-8)):
            raise ValueError("invalid human positions/quaternions")
        root = pos[self._root]
        scaled = np.empty_like(pos)
        scaled[self._root] = root * self._scales[self._root]
        scaled[self._other] = (pos[self._other] - root) * self._scales[self._other, None] + scaled[self._root]
        # Keep the original batched quaternion arithmetic and operation order.
        x0, x1, x2, x3 = (rot[:, i:i+1] for i in range(4))
        y0, y1, y2, y3 = (self._rotations[:, i:i+1] for i in range(4))
        rotation = np.concatenate((x0*y0-x1*y1-x2*y2-x3*y3, x0*y1+x1*y0+x2*y3-x3*y2,
                                   x0*y2-x1*y3+x2*y0+x3*y1, x0*y3+x1*y2-x2*y1+x3*y0), axis=-1)
        rotation /= np.linalg.norm(rotation, axis=1, keepdims=True)
        uv = np.cross(rotation[:, 1:], self._offsets)
        global_offset = self._offsets + 2 * (rotation[:, :1] * uv + np.cross(rotation[:, 1:], uv))
        targets = scaled + global_offset
        for enabled, tasks, indices in zip(self._enabled, self._tasks, self._indices):
            if enabled:
                for task, p, q in zip(tasks, targets[indices], rotation[indices]):
                    task.set_target(mink.SE3.from_rotation_and_translation(mink.SO3(q), p))
        for enabled, tasks in zip(self._enabled, self._tasks):
            if enabled:
                self._solve(tasks)
        qpos = self.configuration.data.qpos.astype(np.float32, copy=True)
        if not np.isfinite(qpos).all():
            raise ValueError("IK produced a non-finite reference")
        foot_z = float(np.min(self.configuration.data.xpos[self._feet, 2]))
        if not np.isfinite(foot_z):
            raise ValueError("IK produced a non-finite foot height")
        self._height_samples += 1
        if self._baseline_z is None:
            self._baseline_z = foot_z
        elif self._height_samples <= 10:
            self._baseline_z = min(self._baseline_z, foot_z)
        z_shift = .04 - self._baseline_z
        qpos[2] += z_shift
        display_pos = targets.astype(np.float32)
        display_pos[:, 2] += z_shift
        self.scaled_human_data = {name: (p, q) for name, p, q in
                                  zip(self.human_body_names, display_pos, rotation.astype(np.float32))}
        return qpos

    def _solve(self, tasks):
        if not tasks:
            return
        def error():
            return float(np.linalg.norm(np.concatenate([t.compute_error(self.configuration) for t in tasks])))
        current = error()
        for _ in range(6):  # Original solve once, then at most five improving iterations.
            velocity = mink.solve_ik(self.configuration, tasks, .005, solver="daqp",
                                     damping=.5, limits=self._limits, constraints=None)
            self.configuration.integrate_inplace(velocity, .005)
            following = error()
            if current - following <= .001:
                break
            current = following
