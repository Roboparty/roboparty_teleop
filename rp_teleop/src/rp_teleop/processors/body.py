"""Shared RP1 output layout and FK; source-specific solvers own their history."""

import time

import numpy as np

from ..contracts.frames import TargetCandidate
from ..contracts.targets import BodyPoints, BodyTarget


def create_body_processor(config):
    if config.source_kind in ("pn", "pnlink"):
        from .pn_body import PNBodyProcessor
        return PNBodyProcessor(config.body, config.preview.stand.joint_names,
                               timeout_ns=config.timeout_ns["body"])
    from .pico_body import PicoBodyProcessor
    return PicoBodyProcessor(config.body, config.preview.stand.joint_names)


def body_poses(prepared):
    # Solvers receive private arrays because GMR mutates its inputs.
    return {name: [np.array(position), np.array(orientation)]
            for name, position, orientation in zip(
                prepared.points.names, prepared.points.positions, prepared.orientations)}


class BodyOutput:
    def __init__(self, model, joint_names):
        import mujoco
        self.mujoco, self.model = mujoco, model
        if model.nq != 35 or model.njnt != 29 or model.jnt_qposadr[0] != 0:
            raise ValueError("RP1 requires a floating base and 28 joints")
        names = tuple(mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, i)
                      for i in range(1, model.njnt))
        if set(names) != set(joint_names) or len(joint_names) != 28:
            raise ValueError("Solver and display joint layouts differ")
        self.names = joint_names
        self.indices = tuple(int(model.jnt_qposadr[names.index(n)+1]) for n in joint_names)
        self.data = mujoco.MjData(model)
        self.body_names = tuple(mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, i)
                                for i in range(1, model.nbody))
        if any(name is None for name in self.body_names):
            raise ValueError("RP1 model requires names for every robot body")

    def candidate(self, prepared, qpos, scaled):
        qpos = np.asarray(qpos)
        if qpos.shape != (35,) or not np.isfinite(qpos).all():
            raise ValueError("Invalid RP1 qpos")
        self.data.qpos[:] = qpos
        self.data.qvel[:] = 0.0
        self.mujoco.mj_forward(self.model, self.data)
        target = BodyTarget(self.names, tuple(qpos[list(self.indices)]),
                            tuple(qpos[:3]), tuple(qpos[3:7]))
        scaled_points = BodyPoints(tuple(scaled), tuple(tuple(pose[0]) for pose in scaled.values()))
        robot_fk = BodyPoints(self.body_names, tuple(tuple(point) for point in self.data.xpos[1:]))
        return TargetCandidate(prepared.frame, time.monotonic_ns(), target,
                               scaled=scaled_points, robot_fk=robot_fk, human=prepared.points)
