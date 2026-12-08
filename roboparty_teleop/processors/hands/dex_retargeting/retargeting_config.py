"""Build RPHand DexPilot with the shared nonlinear hand profile."""

from __future__ import annotations

from dataclasses import dataclass

from .kinematics_adaptor import TableJointKinematicAdaptor
from .optimizer_utils import LPFilter
from .seq_retarget import SeqRetargeting


@dataclass
class RetargetingConfig:
    type: str
    urdf_path: str
    target_joint_names: list[str]
    wrist_link_name: str
    finger_tip_link_names: list[str]
    scaling_factor: float = 1.0
    low_pass_alpha: float = 0.1
    project_dist: float = 0.03
    escape_dist: float = 0.05

    def build(self, hand_profile) -> SeqRetargeting:
        if self.type != "dexpilot" or tuple(self.target_joint_names) != hand_profile.joint_names:
            raise ValueError("RPHand requires DexPilot and the profile's six active joints")
        hand_profile.validate_urdf(self.urdf_path)

        from .optimizer import DexPilotOptimizer
        from .robot_wrapper import RobotWrapper

        robot = RobotWrapper(self.urdf_path)
        for name, (low, high) in hand_profile.joint_limits.items():
            index = robot.get_joint_index(name)
            robot.model.lowerPositionLimit[index] = low
            robot.model.upperPositionLimit[index] = high
        optimizer = DexPilotOptimizer(
            robot,
            self.target_joint_names,
            finger_tip_link_names=self.finger_tip_link_names,
            wrist_link_name=self.wrist_link_name,
            scaling=self.scaling_factor,
            project_dist=self.project_dist,
            escape_dist=self.escape_dist,
        )
        optimizer.set_kinematic_adaptor(
            TableJointKinematicAdaptor(robot, self.target_joint_names, hand_profile)
        )
        return SeqRetargeting(optimizer, LPFilter(self.low_pass_alpha))
