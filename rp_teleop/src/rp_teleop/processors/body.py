"""Pinned GMR solver adapter and RP1 layout validation."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

import numpy as np

from ..contracts.frames import BODY_NAMES
from ..contracts.targets import BodyPoints, BodyTarget
from .body_alignment import LiveBodyAligner


def load_solver():
    # Upstream __init__ imports torch and video/viewer tooling. Load only its
    # solver modules, as in the frozen deployment adapter.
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


class BodyProcessor:
    def __init__(self, config, joint_names):
        import mujoco
        self.mujoco = mujoco
        params, factory = load_solver()
        robot = "rp1_3_28dof"
        params.ROBOT_XML_DICT[robot] = config["robot_xml"]
        params.IK_CONFIG_DICT.setdefault("xrobot", {})[robot] = config["ik_config"]
        self.solver = factory(src_human="xrobot", tgt_robot=robot,
                              actual_human_height=config["actual_human_height"], verbose=False)
        model = self.solver.model
        if model.nq != 35 or model.njnt != 29 or model.jnt_qposadr[0] != 0:
            raise ValueError("RP1 GMR requires a floating base and 28 joints")
        names = tuple(mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, i) for i in range(1, model.njnt))
        if set(names) != set(joint_names) or len(joint_names) != 28:
            raise ValueError("GMR and display joint layouts differ")
        self.names = joint_names
        self.indices = tuple(int(model.jnt_qposadr[names.index(n)+1]) for n in joint_names)
        self.config = config
        self.generation = None
        self.aligner = None
        self.scaled = None
        self.robot_fk = None
        self.human = None
        self._fk_data = mujoco.MjData(model)
        fk_bodies = tuple(
            (body_id, mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body_id))
            for body_id in range(1, int(model.nbody))
        )
        if any(name is None for _, name in fk_bodies):
            raise ValueError("RP1 GMR model requires names for every robot body")
        self._fk_body_ids = tuple(body_id for body_id, _ in fk_bodies)
        self._fk_body_names = tuple(str(name) for _, name in fk_bodies)

    def _forward_kinematics(self, qpos: np.ndarray) -> BodyPoints:
        self._fk_data.qpos[:] = qpos
        self._fk_data.qvel[:] = 0.0
        self.mujoco.mj_forward(self.solver.model, self._fk_data)
        positions = self._fk_data.xpos[list(self._fk_body_ids)]
        if not np.all(np.isfinite(positions)):
            raise ValueError("Invalid RP1 FK positions")
        return BodyPoints(
            self._fk_body_names,
            tuple(tuple(float(value) for value in row) for row in positions),
        )

    def process(self, frame):
        self.scaled = None
        self.robot_fk = None
        self.human = None
        if frame.generation != self.generation:
            self.aligner = LiveBodyAligner(
                align_pelvis_xy_yaw=self.config.get("align_pelvis_xy_yaw", True),
                min_link_height_m=self.config.get("min_link_height_m", 0),
                height_strategy=self.config.get("height_strategy", "bootstrap"),
                bootstrap_frames=int(self.config.get("height_bootstrap_frames", 30)),
            )
            self.solver.configuration.update(self.solver.model.qpos0.copy())
            self.generation = frame.generation
        poses = np.asarray(frame.values).reshape(24, 7)
        human = {n: [p[:3].copy(), p[3:].copy()] for n, p in zip(BODY_NAMES, poses)}
        aligned = self.aligner.process(human)
        self.human = BodyPoints(
            BODY_NAMES,
            tuple(tuple(float(value) for value in aligned.poses[name][0]) for name in BODY_NAMES),
        )
        qpos = np.asarray(self.solver.retarget(aligned.poses)).reshape(-1)
        if qpos.shape != (35,) or not np.isfinite(qpos).all():
            raise ValueError("Invalid GMR qpos")
        scaled = self.solver.scaled_human_data
        self.scaled = BodyPoints(tuple(scaled), tuple(tuple(pose[0]) for pose in scaled.values()))
        self.robot_fk = self._forward_kinematics(qpos)
        return BodyTarget(self.names, tuple(qpos[list(self.indices)]), tuple(qpos[:3]), tuple(qpos[3:7]))
