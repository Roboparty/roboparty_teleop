"""Repository and asset locations used by launch defaults."""

from __future__ import annotations

import os
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent
ASSETS_DIR = PROJECT_ROOT / "assets"
ROBOT_ASSETS_DIR = ASSETS_DIR / "robots"

DEFAULT_RP1_ROBOT_XML = (
    ROBOT_ASSETS_DIR / "rp1_description" / "mjcf" / "robot_24dof.teleop.xml"
)
DEFAULT_RP1_GMR_IK_CONFIG = ASSETS_DIR / "gmr" / "xrobot_to_rp1_24dof.json"
DEFAULT_RP1_VISUALIZATION_CONFIG = PROJECT_ROOT / "configs" / "robots" / "rp1_24dof.yaml"
DEFAULT_RP1_28DOF_ROBOT_XML = (
    ROBOT_ASSETS_DIR / "rp1_description" / "mjcf" / "robot_28dof.teleop.xml"
)
DEFAULT_RP1_28DOF_GMR_IK_CONFIG = ASSETS_DIR / "gmr" / "xrobot_to_rp1_28dof.json"
DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG = PROJECT_ROOT / "configs" / "robots" / "rp1_28dof.yaml"
# FRAX reads URDF only; rp1.urdf has the same kinematics as robot_28dof.teleop.xml.
DEFAULT_RP1_28DOF_URDF = ROBOT_ASSETS_DIR / "rp1_description" / "urdf" / "rp1.urdf"
DEFAULT_RP1_28DOF_FRAX_SPHERES = ASSETS_DIR / "frax" / "rp1_28dof_spheres.yml"
# Separate Python >= 3.11 environment from scripts/setup_frax_env.sh.
DEFAULT_FRAX_PYTHON = PROJECT_ROOT / ".venv-frax" / "bin" / "python"
DEFAULT_PN_CALIBRATION = ASSETS_DIR / "pn" / "pn_axis_to_rp1_28dof_current.json"
DEFAULT_PN_NEUTRAL_CALIBRATION = ASSETS_DIR / "pn" / "pn_axis_to_rp1_28dof_neutral.json"
DEFAULT_SKELETON_TEMPLATE = ASSETS_DIR / "pico" / "standard_skeleton.json"
DEFAULT_PN_RP1_SDK_DIR = PACKAGE_ROOT / "vendor" / "pnlink"

HAND_ASSETS_DIR = ASSETS_DIR / "hands"
RPHAND_ASSETS_DIR = HAND_ASSETS_DIR / "rphand"
DEFAULT_RPHAND_LEFT_URDF = RPHAND_ASSETS_DIR / "left" / "rphand_left.urdf"
DEFAULT_RPHAND_RIGHT_URDF = RPHAND_ASSETS_DIR / "right" / "rphand_right.urdf"
DEFAULT_RPHAND_COUPLING = RPHAND_ASSETS_DIR / "kinematics" / "rphand_coupling.json"
HAND_CONFIGS_DIR = PROJECT_ROOT / "configs" / "hands"
DEFAULT_RPHAND_CONFIG = HAND_CONFIGS_DIR / "rphand.yaml"
DEFAULT_RPHAND_CONTROLLER_CONFIG = HAND_CONFIGS_DIR / "controller.yaml"
DEFAULT_RPHAND_DEXPILOT_CONFIG = HAND_CONFIGS_DIR / "rp_hand_dexpilot.yaml"
DEFAULT_PN_HAND_DEXPILOT_CONFIG = HAND_CONFIGS_DIR / "pn_hand_dexpilot.yaml"


def asset_environment_defaults() -> dict[str, str]:
    """Return asset paths that YAML may expand when the env var is unset."""

    return {
        "TELEOP_ASSETS": str(ASSETS_DIR),
        "RP1_ROBOT_XML": str(DEFAULT_RP1_ROBOT_XML),
        "RP1_GMR_IK_CONFIG": str(DEFAULT_RP1_GMR_IK_CONFIG),
        "RP1_VISUALIZATION_CONFIG": str(DEFAULT_RP1_VISUALIZATION_CONFIG),
        "RP1_28DOF_ROBOT_XML": str(DEFAULT_RP1_28DOF_ROBOT_XML),
        "RP1_28DOF_GMR_IK_CONFIG": str(DEFAULT_RP1_28DOF_GMR_IK_CONFIG),
        "RP1_28DOF_VISUALIZATION_CONFIG": str(DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG),
        "RP1_28DOF_URDF": str(DEFAULT_RP1_28DOF_URDF),
        "RP1_28DOF_FRAX_SPHERES": str(DEFAULT_RP1_28DOF_FRAX_SPHERES),
        "FRAX_PYTHON": str(DEFAULT_FRAX_PYTHON),
        "PN_CALIBRATION": str(DEFAULT_PN_CALIBRATION),
        "PN_NEUTRAL_CALIBRATION": str(DEFAULT_PN_NEUTRAL_CALIBRATION),
        "PN_RP1_SDK_DIR": str(DEFAULT_PN_RP1_SDK_DIR),
        "RPHAND_LEFT_URDF": str(DEFAULT_RPHAND_LEFT_URDF),
        "RPHAND_RIGHT_URDF": str(DEFAULT_RPHAND_RIGHT_URDF),
        "RPHAND_COUPLING": str(DEFAULT_RPHAND_COUPLING),
        "RPHAND_CONFIG": str(DEFAULT_RPHAND_CONFIG),
        "RPHAND_CONTROLLER_CONFIG": str(DEFAULT_RPHAND_CONTROLLER_CONFIG),
        "RPHAND_DEXPILOT_CONFIG": str(DEFAULT_RPHAND_DEXPILOT_CONFIG),
        "PN_HAND_DEXPILOT_CONFIG": str(DEFAULT_PN_HAND_DEXPILOT_CONFIG),
    }


def resolve_config_environment() -> dict[str, str]:
    """Merge process environment over the repository asset defaults."""

    resolved = asset_environment_defaults()
    resolved.update(os.environ)
    return resolved
