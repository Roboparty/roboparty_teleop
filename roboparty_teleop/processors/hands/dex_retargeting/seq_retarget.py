"""Stateful active-joint solving, smoothing, and passive-joint expansion."""

from __future__ import annotations

import numpy as np


class SeqRetargeting:
    def __init__(self, optimizer, lp_filter):
        self.optimizer = optimizer
        self.joint_limits = optimizer.robot.joint_limits[optimizer.idx_pin2target]
        optimizer.set_joint_limit(self.joint_limits, epsilon=0.0)
        self.filter = lp_filter
        self.reset()

    def retarget(self, ref_value):
        qpos = self.optimizer.retarget(
            ref_value=ref_value.astype(np.float32),
            fixed_qpos=np.array([], dtype=np.float32),
            last_qpos=np.clip(self.last_qpos, self.joint_limits[:, 0], self.joint_limits[:, 1]),
        )
        self.last_qpos = qpos
        return self._expand(self.filter.next(qpos))

    def _expand(self, active):
        qpos = np.zeros(self.optimizer.robot.dof)
        qpos[self.optimizer.idx_pin2target] = active
        return self.optimizer.adaptor.forward_qpos(qpos)

    def get_qpos(self):
        return self._expand(self.last_qpos)

    def reset(self):
        self.last_qpos = self.joint_limits.mean(1).astype(np.float32)
        self.optimizer.projected[:] = False
        self.filter.reset()

    @property
    def joint_names(self):
        return self.optimizer.robot.dof_joint_names
