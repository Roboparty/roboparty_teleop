"""Pinocchio robot wrapper with lazy pinocchio import."""

from __future__ import annotations

from typing import Any, List

import numpy as np
import numpy.typing as npt


class RobotWrapper:
    """This class does not take mimic joint into consideration."""

    def __init__(self, urdf_path: str):
        import pinocchio as pin

        self._pin: Any = pin
        self.model = pin.buildModelFromUrdf(urdf_path)
        self.data = self.model.createData()

        if self.model.nv != self.model.nq:
            raise NotImplementedError("Can not handle robot with special joint.")

    @property
    def dof_joint_names(self) -> List[str]:
        nqs = self.model.nqs
        return [name for i, name in enumerate(self.model.names) if nqs[i] > 0]

    @property
    def dof(self) -> int:
        return self.model.nq

    @property
    def link_names(self) -> List[str]:
        return [frame.name for frame in self.model.frames]

    @property
    def joint_limits(self):
        lower = self.model.lowerPositionLimit
        upper = self.model.upperPositionLimit
        return np.stack([lower, upper], axis=1)

    def get_joint_index(self, name: str):
        return self.dof_joint_names.index(name)

    def get_link_index(self, name: str):
        if name not in self.link_names:
            raise ValueError(f"{name} is not a link name. Valid link names: \n{self.link_names}")
        return self.model.getFrameId(name, self._pin.BODY)

    def compute_forward_kinematics(self, qpos: npt.NDArray):
        self._pin.forwardKinematics(self.model, self.data, qpos)

    def get_link_pose(self, link_id: int) -> npt.NDArray:
        pose = self._pin.updateFramePlacement(self.model, self.data, link_id)
        return pose.homogeneous

    def compute_single_link_local_jacobian(self, qpos, link_id: int) -> npt.NDArray:
        return self._pin.computeFrameJacobian(self.model, self.data, qpos, link_id)
