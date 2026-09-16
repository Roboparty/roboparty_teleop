"""Repository and asset locations used by launch defaults."""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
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
    }


def resolve_config_environment() -> dict[str, str]:
    """Merge process environment over the repository asset defaults."""

    resolved = asset_environment_defaults()
    resolved.update(os.environ)
    return resolved
