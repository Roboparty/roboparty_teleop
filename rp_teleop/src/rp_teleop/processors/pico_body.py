"""PICO's pinned GMR adapter and generation reset."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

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
        self.generation = None

    def process(self, prepared):
        if prepared.frame.generation != self.generation:
            self.solver.configuration.update(self.solver.model.qpos0.copy())
            self.generation = prepared.frame.generation
        qpos = self.solver.retarget(body_poses(prepared))
        return self.output.candidate(prepared, qpos, self.solver.scaled_human_data)
