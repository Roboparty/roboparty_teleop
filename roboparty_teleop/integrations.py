"""Lazy factories for external GMR and Roboparty implementations."""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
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


def _adapt_gmr_mink(motion):
    if hasattr(motion, "mink"):
        import mink
        # Pinned GMR passes limits as arg 6; Mink 1.3 uses that slot for safety_break.
        def solve_ik(configuration, tasks, dt, solver, damping, limits):
            return mink.solve_ik(configuration, tasks, dt, solver=solver,
                                 damping=damping, limits=limits)
        motion.mink = SimpleNamespace(**{**vars(mink), "solve_ik": solve_ik})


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
        _adapt_gmr_mink(motion)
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
    _adapt_gmr_mink(motion)
    return motion.GeneralMotionRetargeting, params.IK_CONFIG_DICT, params.ROBOT_XML_DICT


def create_rp1_gmr(
    *,
    target_robot: str = "rp1_3_24dof",
    actual_human_height: float = 1.75,
    robot_xml: str | None = None,
    ik_config: str | None = None,
    verbose: bool = False,
    max_iter: int | None = None,
    velocity_limit: float | None = None,
) -> Any:
    xml_path = _existing_gmr_asset(robot_xml, "robot_xml")
    ik_path = _existing_gmr_asset(ik_config, "ik_config")
    if not math.isfinite(float(actual_human_height)) or float(actual_human_height) <= 0:
        raise ValueError("human height must be positive and finite")
    if max_iter is not None and (type(max_iter) is not int or max_iter < 0):
        raise ValueError("max_iter must be a non-negative integer")
    if velocity_limit is not None and (not math.isfinite(float(velocity_limit)) or float(velocity_limit) <= 0):
        raise ValueError("velocity_limit must be positive and finite")
    if max_iter is not None or velocity_limit is not None:
        cfg = json.loads(ik_path.read_text())
        if any(cfg.get(key) for key in ("joint_groups", "task_groups", "joint_limits", "upper_body_scale")):
            raise ValueError("GMR does not support grouped IK or scale calibration")
        if not math.isfinite(cfg["human_height_assumption"]) or cfg["human_height_assumption"] <= 0:
            raise ValueError("human heights must be positive and finite")
        if any(not math.isfinite(v) or v <= 0 for v in cfg["human_scale_table"].values()):
            raise ValueError("human scales must be positive and finite")
        for table in (cfg["ik_match_table1"], cfg["ik_match_table2"]):
            for _, pw, rw, pos, rot in table.values():
                if (pw < 0 or rw < 0 or len(pos) != 3 or len(rot) != 4
                        or not all(math.isfinite(v) for v in (pw, rw, *pos, *rot))
                        or sum(v*v for v in rot) < 1e-16):
                    raise ValueError("invalid IK weights or position/quaternion offsets")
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
    if max_iter is not None:
        retargeter.max_iter = max_iter
    if velocity_limit is not None:
        import mink
        import mujoco
        limits = {model.joint(i).name: float(velocity_limit) for i in range(model.njnt)
                  if model.jnt_type[i] != mujoco.mjtJoint.mjJNT_FREE}
        retargeter.ik_limits.append(mink.VelocityLimit(model, limits))
    if model is not None:
        print(
            f"[GMR] loaded {target_robot}: nq={int(model.nq)} nv={int(model.nv)} "
            f"nbody={int(model.nbody)} nu={int(model.nu)} xml={xml_path}"
        )
    return retargeter


def create_roboparty_arm_ik(*, repository: str, visualization: bool = False) -> Any:
    repository_path = str(Path(repository).expanduser().resolve())
    if repository_path not in sys.path:
        sys.path.insert(0, repository_path)
    module = importlib.import_module("teleop.robot_control.robot_arm_ik")
    return module.RPOArmIK(Unit_Test=False, Visualization=visualization)
