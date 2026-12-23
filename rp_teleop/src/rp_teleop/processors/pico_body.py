"""PICO's pinned GMR adapter and generation reset."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

import numpy as np

from .body import BodyOutput, body_poses


def load_solver():
    # Upstream __init__ imports torch and video/viewer tooling. Load only GMR.
    name = "general_motion_retargeting"
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("GMR is unavailable; run uv sync --extra gmr")
    directory = Path(next(iter(spec.submodule_search_locations)))
    if name not in sys.modules:
        package = ModuleType(name)
        package.__path__ = [str(directory)]
        package.__spec__ = spec
        sys.modules[name] = package
    for suffix in ("params", "motion_retarget"):
        full_name = f"{name}.{suffix}"
        if full_name not in sys.modules:
            module_spec = importlib.util.spec_from_file_location(full_name, directory / f"{suffix}.py")
            module = importlib.util.module_from_spec(module_spec)
            sys.modules[full_name] = module
            try:
                module_spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(full_name, None)
                raise
    return sys.modules[f"{name}.params"], sys.modules[f"{name}.motion_retarget"].GeneralMotionRetargeting


class PicoGrounding:
    """Calibrate a fixed root correction from RP1 foot geometry."""

    def __init__(self, config):
        options = config.get("grounding", {})
        if not isinstance(options, dict):
            raise ValueError("grounding must be a mapping")
        self.enabled = bool(options.get("enabled", False))
        self.clearance_m = float(options.get("clearance_m", 0.004))
        self.calibration_frames = int(options.get("calibration_frames", 30))
        self.max_push_up_m = float(options.get("max_push_up_m", 0.02))
        if not np.isfinite(self.clearance_m) or self.clearance_m < 0:
            raise ValueError("grounding.clearance_m must be finite and nonnegative")
        if self.calibration_frames <= 0:
            raise ValueError("grounding.calibration_frames must be positive")
        if not np.isfinite(self.max_push_up_m) or self.max_push_up_m < 0:
            raise ValueError("grounding.max_push_up_m must be finite and nonnegative")
        self.reset()

    def reset(self):
        self._samples = []
        self.offset_m = 0.0
        self.ready = not self.enabled

    def apply(self, qpos, sole_min_height):
        corrected = np.asarray(qpos, dtype=np.float64).copy()
        if not self.enabled:
            return corrected

        raw_sole = float(sole_min_height(corrected))
        if not self.ready:
            self._samples.append(raw_sole)
            if len(self._samples) >= self.calibration_frames:
                self.offset_m = self.clearance_m - float(np.median(self._samples))
                self.ready = True

        corrected[2] += self.offset_m
        corrected_sole = raw_sole + self.offset_m
        if corrected_sole < self.clearance_m:
            corrected[2] += min(
                self.clearance_m - corrected_sole,
                self.max_push_up_m,
            )
        return corrected


class PicoBodyProcessor:
    minimum_period_ns = 0

    def __init__(self, config, joint_names):
        params, factory = load_solver()
        robot, source = "rp1_3_28dof", "xrobot"
        params.ROBOT_XML_DICT[robot] = config["robot_xml"]
        params.IK_CONFIG_DICT.setdefault(source, {})[robot] = config["ik_config"]
        self.solver = factory(src_human=source, tgt_robot=robot,
                              actual_human_height=config["actual_human_height"], verbose=False)
        self.output = BodyOutput(self.solver.model, joint_names)
        self.grounding = PicoGrounding(config)
        self.generation = None

    def process(self, prepared):
        if prepared.frame.generation != self.generation:
            self.solver.configuration.update(self.solver.model.qpos0.copy())
            self.grounding.reset()
            self.generation = prepared.frame.generation
        qpos = self.solver.retarget(body_poses(prepared))
        qpos = self.grounding.apply(qpos, self.output.robot_sole_min_height)
        return self.output.candidate(prepared, qpos, self.solver.scaled_human_data)
