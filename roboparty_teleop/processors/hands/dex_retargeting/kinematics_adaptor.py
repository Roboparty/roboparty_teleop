"""Passive joint values and chain-rule slopes from the shared hand profile."""

from __future__ import annotations

import numpy as np


class TableJointKinematicAdaptor:
    def __init__(self, robot, target_joint_names, profile):
        self.idx_pin2target = np.array([robot.get_joint_index(n) for n in target_joint_names])
        self.idx_pin2source = np.array([robot.get_joint_index(c.driver) for c in profile.couplings])
        self.idx_pin2mimic = np.array([robot.get_joint_index(c.follower) for c in profile.couplings])
        self.idx_target2source = np.array([target_joint_names.index(c.driver) for c in profile.couplings])
        self._entries = tuple(zip(self.idx_pin2source, self.idx_pin2mimic, profile.couplings))
        self._slopes = np.zeros(len(profile.couplings))

    def forward_qpos(self, qpos):
        # Each objective evaluation updates the slopes before its Jacobian.
        for i, (source, follower, curve) in enumerate(self._entries):
            qpos[follower], self._slopes[i] = curve.evaluate(qpos[source])
        return qpos

    def backward_jacobian(self, jacobian):
        active = jacobian[..., self.idx_pin2target]
        passive = jacobian[..., self.idx_pin2mimic] * self._slopes
        for i, index in enumerate(self.idx_target2source):
            active[..., index] += passive[..., i]
        return active
