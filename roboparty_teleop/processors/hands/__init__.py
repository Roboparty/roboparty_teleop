"""RP-Hand kinematics, controller mapping, PICO/PN geometry, and lazy DexPilot solver."""

from .controller import (
    DEFAULT_CONTROLLER_CONFIG,
    controller_target,
    load_controller_config,
    validate_controller_config,
)
from .dexpilot import (
    RPHandRetargeter,
    TARGET_JOINT_NAMES,
    THUMB_FLEXION_JOINT,
    THUMB_SIDE_JOINT,
)
from .hand_model import HandModelProfile, JointCoupling
from .mapping import HandCountMapping
from .pico_hand import (
    CANONICAL_HAND_JOINT_COUNT,
    HAND_POINT_INDICES,
    OPENXR_TO_CANONICAL_ORDER,
    RP_HAND_BASIS,
    WRIST_INDEX,
    canonical_hand_to_points,
    canonical_pose,
    hand_state_to_points,
    openxr_hand_to_points,
    quaternion_xyzw_to_matrix,
)
from .pn_hand import (
    DEFAULT_PN_HAND_BASIS,
    DEFAULT_PN_HAND_TIP_LENGTHS,
    NATIVE_TO_CANONICAL,
    PN_HAND_FINGERS,
    native_pose_to_canonical,
    pn_hand_to_points,
    world_from_local,
)

__all__ = [
    "CANONICAL_HAND_JOINT_COUNT",
    "DEFAULT_CONTROLLER_CONFIG",
    "DEFAULT_PN_HAND_BASIS",
    "DEFAULT_PN_HAND_TIP_LENGTHS",
    "HAND_POINT_INDICES",
    "HandCountMapping",
    "HandModelProfile",
    "JointCoupling",
    "NATIVE_TO_CANONICAL",
    "OPENXR_TO_CANONICAL_ORDER",
    "PN_HAND_FINGERS",
    "RPHandRetargeter",
    "RP_HAND_BASIS",
    "TARGET_JOINT_NAMES",
    "THUMB_FLEXION_JOINT",
    "THUMB_SIDE_JOINT",
    "WRIST_INDEX",
    "canonical_hand_to_points",
    "canonical_pose",
    "controller_target",
    "hand_state_to_points",
    "load_controller_config",
    "native_pose_to_canonical",
    "openxr_hand_to_points",
    "pn_hand_to_points",
    "quaternion_xyzw_to_matrix",
    "validate_controller_config",
    "world_from_local",
]
