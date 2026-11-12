"""Lazy factories for external GMR and Roboparty implementations."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from typing import Any


def _existing_gmr_asset(value: str | None, name: str) -> Path:
    if value is None or not str(value).strip():
        raise ValueError(
            f"{name} is required: official GMR does not register RP1; "
            "pass this repository's MJCF and IK JSON"
        )
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"{name} not found: {path}")
    return path


def import_gmr_solver() -> tuple[Any, Any, Any]:
    """Load official GMR's IK solver without executing the package ``__init__``.

    ``general_motion_retargeting/__init__.py`` imports the MuJoCo motion viewer,
    ``imageio``, and ``kinematics_model`` (torch). Teleop only needs
    ``motion_retarget`` and ``params``.
    """

    motion = sys.modules.get("general_motion_retargeting.motion_retarget")
    params = sys.modules.get("general_motion_retargeting.params")
    if (
        motion is not None
        and params is not None
        and hasattr(motion, "GeneralMotionRetargeting")
        and hasattr(params, "IK_CONFIG_DICT")
        and hasattr(params, "ROBOT_XML_DICT")
    ):
        return motion.GeneralMotionRetargeting, params.IK_CONFIG_DICT, params.ROBOT_XML_DICT

    spec = importlib.util.find_spec("general_motion_retargeting")
    search = getattr(spec, "submodule_search_locations", None) if spec is not None else None
    if spec is None or not search:
        raise ImportError(
            "official general_motion_retargeting is not installed; "
            "run: uv sync --extra gmr"
        )
    package_dir = Path(search[0])
    package = sys.modules.get("general_motion_retargeting")
    if package is None or not getattr(package, "__path__", None):
        package = ModuleType("general_motion_retargeting")
        package.__path__ = [str(package_dir)]
        package.__file__ = str(package_dir / "__init__.py")
        sys.modules["general_motion_retargeting"] = package

    def load_submodule(name: str) -> Any:
        full_name = f"general_motion_retargeting.{name}"
        existing = sys.modules.get(full_name)
        if existing is not None:
            return existing
        path = package_dir / f"{name}.py"
        submodule_spec = importlib.util.spec_from_file_location(full_name, path)
        if submodule_spec is None or submodule_spec.loader is None:
            raise ImportError(f"cannot load {full_name} from {path}")
        module = importlib.util.module_from_spec(submodule_spec)
        sys.modules[full_name] = module
        submodule_spec.loader.exec_module(module)
        return module

    params = load_submodule("params")
    motion = load_submodule("motion_retarget")
    return motion.GeneralMotionRetargeting, params.IK_CONFIG_DICT, params.ROBOT_XML_DICT


def create_rp1_gmr(
    *,
    target_robot: str = "rp1_3_24dof",
    actual_human_height: float = 1.75,
    robot_xml: str | None = None,
    ik_config: str | None = None,
    verbose: bool = False,
) -> Any:
    xml_path = _existing_gmr_asset(robot_xml, "robot_xml")
    ik_path = _existing_gmr_asset(ik_config, "ik_config")
    GeneralMotionRetargeting, IK_CONFIG_DICT, ROBOT_XML_DICT = import_gmr_solver()

    ROBOT_XML_DICT[target_robot] = xml_path
    IK_CONFIG_DICT.setdefault("xrobot", {})[target_robot] = ik_path
    retargeter = GeneralMotionRetargeting(
        src_human="xrobot",
        tgt_robot=target_robot,
        actual_human_height=float(actual_human_height),
        verbose=verbose,
    )
    model = getattr(retargeter, "model", None)
    if model is not None:
        print(
            f"[GMR] loaded {target_robot}: nq={int(model.nq)} nv={int(model.nv)} "
            f"nbody={int(model.nbody)} nu={int(model.nu)} xml={xml_path}"
        )
    return retargeter


def create_rp1_motion_tracking(**options: Any) -> Any:
    from .processors.motion_tracking import MotionTrackingRetargeter

    return MotionTrackingRetargeter(**options)


def create_roboparty_arm_ik(*, repository: str, visualization: bool = False) -> Any:
    repository_path = str(Path(repository).expanduser().resolve())
    if repository_path not in sys.path:
        sys.path.insert(0, repository_path)
    module = importlib.import_module("teleop.robot_control.robot_arm_ik")
    return module.RPOArmIK(Unit_Test=False, Visualization=visualization)
