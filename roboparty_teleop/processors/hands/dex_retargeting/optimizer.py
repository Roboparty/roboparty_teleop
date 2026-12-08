"""DexPilot NLopt SLSQP optimizer with lazy nlopt import."""

from __future__ import annotations

from abc import abstractmethod
from typing import List, Optional

import numpy as np

from .kinematics_adaptor import TableJointKinematicAdaptor
from .robot_wrapper import RobotWrapper


class Optimizer:
    def __init__(
        self,
        robot: RobotWrapper,
        target_joint_names: List[str],
        target_link_human_indices: np.ndarray,
    ):
        import nlopt

        self.robot = robot
        self.num_joints = robot.dof

        joint_names = robot.dof_joint_names
        idx_pin2target = []
        for target_joint_name in target_joint_names:
            if target_joint_name not in joint_names:
                raise ValueError(f"Joint {target_joint_name} given does not appear to be in robot XML.")
            idx_pin2target.append(joint_names.index(target_joint_name))
        self.target_joint_names = target_joint_names
        self.idx_pin2target = np.array(idx_pin2target)

        self.idx_pin2fixed = np.array([i for i in range(robot.dof) if i not in idx_pin2target], dtype=int)
        self.opt = nlopt.opt(nlopt.LD_SLSQP, len(idx_pin2target))
        self.opt_dof = len(idx_pin2target)

        self.target_link_human_indices = target_link_human_indices
        self.adaptor: Optional[TableJointKinematicAdaptor] = None

    def set_joint_limit(self, joint_limits: np.ndarray, epsilon=1e-3):
        if joint_limits.shape != (self.opt_dof, 2):
            raise ValueError(f"Expect joint limits have shape: {(self.opt_dof, 2)}, but get {joint_limits.shape}")
        self.opt.set_lower_bounds((joint_limits[:, 0] - epsilon).tolist())
        self.opt.set_upper_bounds((joint_limits[:, 1] + epsilon).tolist())

    def get_link_indices(self, target_link_names):
        return [self.robot.get_link_index(link_name) for link_name in target_link_names]

    def set_kinematic_adaptor(self, adaptor: TableJointKinematicAdaptor):
        self.adaptor = adaptor
        self.idx_pin2fixed = np.array([x for x in self.idx_pin2fixed if x not in adaptor.idx_pin2mimic], dtype=int)

    def retarget(self, ref_value, fixed_qpos, last_qpos):
        """Compute retargeting results using non-linear optimization."""
        if len(fixed_qpos) != len(self.idx_pin2fixed):
            raise ValueError(
                f"Optimizer has {len(self.idx_pin2fixed)} joints but non_target_qpos {fixed_qpos} is given"
            )
        objective_fn = self.get_objective_function(ref_value, fixed_qpos, np.array(last_qpos).astype(np.float32))
        self.opt.set_min_objective(objective_fn)
        return np.array(self.opt.optimize(last_qpos), dtype=np.float32)

    @abstractmethod
    def get_objective_function(self, ref_value: np.ndarray, fixed_qpos: np.ndarray, last_qpos: np.ndarray):
        pass


class DexPilotOptimizer(Optimizer):
    """Retargeting optimizer using the method proposed in DexPilot.

    Adapted for RPHand's five fingertips and wrist-local six-point input.
    """

    def __init__(
        self,
        robot: RobotWrapper,
        target_joint_names: List[str],
        finger_tip_link_names: List[str],
        wrist_link_name: str,
        huber_delta=0.03,
        norm_delta=4e-3,
        project_dist=0.03,
        escape_dist=0.05,
        eta1=1e-4,
        eta2=3e-2,
        scaling=1.0,
    ):
        if len(finger_tip_link_names) != 5:
            raise ValueError("RPHand requires five fingertip links")
        self.num_fingers = len(finger_tip_link_names)

        origin_link_index, task_link_index = self.generate_link_indices(self.num_fingers)

        target_link_human_indices = np.asarray([origin_link_index, task_link_index])
        link_names = [wrist_link_name] + finger_tip_link_names
        target_origin_link_names = [link_names[index] for index in origin_link_index]
        target_task_link_names = [link_names[index] for index in task_link_index]

        super().__init__(robot, target_joint_names, target_link_human_indices)
        self.origin_link_names = target_origin_link_names
        self.task_link_names = target_task_link_names
        self.scaling = scaling
        self.huber_delta = float(huber_delta)
        self.norm_delta = norm_delta

        self.project_dist = project_dist
        self.escape_dist = escape_dist
        self.eta1 = eta1
        self.eta2 = eta2

        self.computed_link_names = list(set(target_origin_link_names).union(set(target_task_link_names)))
        self.origin_link_indices = np.asarray(
            [self.computed_link_names.index(name) for name in target_origin_link_names], dtype=int
        )
        self.task_link_indices = np.asarray(
            [self.computed_link_names.index(name) for name in target_task_link_names], dtype=int
        )
        self.computed_link_indices = self.get_link_indices(self.computed_link_names)
        self.opt.set_ftol_abs(1e-6)

        self.projected, self.s2_project_index_origin, self.s2_project_index_task, self.projected_dist = (
            self.set_dexpilot_cache(self.num_fingers, eta1, eta2)
        )

    @staticmethod
    def generate_link_indices(num_fingers):
        origin_link_index = []
        task_link_index = []
        for i in range(1, num_fingers):
            for j in range(i + 1, num_fingers + 1):
                origin_link_index.append(j)
                task_link_index.append(i)
        for i in range(1, num_fingers + 1):
            origin_link_index.append(0)
            task_link_index.append(i)
        return origin_link_index, task_link_index

    @staticmethod
    def set_dexpilot_cache(num_fingers, eta1, eta2):
        projected = np.zeros(num_fingers * (num_fingers - 1) // 2, dtype=bool)
        s2_project_index_origin = []
        s2_project_index_task = []
        for i in range(0, num_fingers - 2):
            for j in range(i + 1, num_fingers - 1):
                s2_project_index_origin.append(j)
                s2_project_index_task.append(i)
        projected_dist = np.array([eta1] * (num_fingers - 1) + [eta2] * ((num_fingers - 1) * (num_fingers - 2) // 2))
        return projected, s2_project_index_origin, s2_project_index_task, projected_dist

    def get_objective_function(self, target_vector: np.ndarray, fixed_qpos: np.ndarray, last_qpos: np.ndarray):
        qpos = np.zeros(self.num_joints)
        qpos[self.idx_pin2fixed] = fixed_qpos

        len_proj = len(self.projected)
        len_s2 = len(self.s2_project_index_task)
        len_s1 = len_proj - len_s2

        target_vec_dist = np.linalg.norm(target_vector[:len_proj], axis=1)
        self.projected[:len_s1][target_vec_dist[0:len_s1] < self.project_dist] = True
        self.projected[:len_s1][target_vec_dist[0:len_s1] > self.escape_dist] = False
        self.projected[len_s1:len_proj] = np.logical_and(
            self.projected[:len_s1][self.s2_project_index_origin], self.projected[:len_s1][self.s2_project_index_task]
        )
        self.projected[len_s1:len_proj] = np.logical_and(
            self.projected[len_s1:len_proj], target_vec_dist[len_s1:len_proj] <= 0.03
        )

        normal_weight = np.ones(len_proj, dtype=np.float32) * 1
        high_weight = np.array([200] * len_s1 + [400] * len_s2, dtype=np.float32)
        weight = np.where(self.projected, high_weight, normal_weight)
        weight = np.concatenate(
            [weight, np.ones(self.num_fingers, dtype=np.float32) * (len_proj + self.num_fingers)]
        )

        normal_vec = target_vector * self.scaling
        dir_vec = target_vector[:len_proj] / (target_vec_dist[:, None] + 1e-6)
        projected_vec = dir_vec * self.projected_dist[:, None]

        reference_vec = np.where(self.projected[:, None], projected_vec, normal_vec[:len_proj])
        reference_vec = np.concatenate([reference_vec, normal_vec[len_proj:]], axis=0)
        reference_vec = np.asarray(reference_vec, dtype=np.float64)

        def objective(x: np.ndarray, grad: np.ndarray) -> float:
            qpos[self.idx_pin2target] = x
            if self.adaptor is not None:
                qpos[:] = self.adaptor.forward_qpos(qpos)[:]

            self.robot.compute_forward_kinematics(qpos)
            target_link_poses = [self.robot.get_link_pose(index) for index in self.computed_link_indices]
            body_pos = np.array([pose[:3, 3] for pose in target_link_poses])

            origin_link_pos = body_pos[self.origin_link_indices, :]
            task_link_pos = body_pos[self.task_link_indices, :]
            robot_vec = task_link_pos - origin_link_pos

            error = robot_vec - reference_vec
            vec_dist = np.linalg.norm(error, axis=1)
            quadratic = vec_dist < self.huber_delta
            losses = np.where(
                quadratic,
                0.5 * np.square(vec_dist) / self.huber_delta,
                vec_dist - 0.5 * self.huber_delta,
            )
            result = float(np.sum(losses * weight) / robot_vec.shape[0])

            if grad.size > 0:
                jacobians = []
                for i, index in enumerate(self.computed_link_indices):
                    link_body_jacobian = self.robot.compute_single_link_local_jacobian(qpos, index)[:3, ...]
                    link_pose = target_link_poses[i]
                    link_rot = link_pose[:3, :3]
                    jacobians.append(link_rot @ link_body_jacobian)

                jacobians = np.stack(jacobians, axis=0)
                distance_scale = np.divide(
                    1.0,
                    vec_dist,
                    out=np.zeros_like(vec_dist),
                    where=vec_dist > 1e-12,
                )
                distance_scale[quadratic] = 1.0 / self.huber_delta
                grad_vec = (
                    error
                    * distance_scale[:, None]
                    * (weight / robot_vec.shape[0])[:, None]
                )
                grad_pos = np.zeros_like(body_pos)
                np.add.at(grad_pos, self.origin_link_indices, -grad_vec)
                np.add.at(grad_pos, self.task_link_indices, grad_vec)

                if self.adaptor is not None:
                    jacobians = self.adaptor.backward_jacobian(jacobians)
                else:
                    jacobians = jacobians[..., self.idx_pin2target]

                grad_qpos = np.einsum("li,lij->j", grad_pos, np.asarray(jacobians))
                grad_qpos += 2 * self.norm_delta * (x - last_qpos)
                grad[:] = grad_qpos[:]

            return result

        return objective
