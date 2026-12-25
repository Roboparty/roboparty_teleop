#!/usr/bin/env python3
"""Replay one recorded PICO clip through several teleop configs and compare.

Each config's body processor (aligner + GMR / SOMA / FRAX backend) runs every
frame in order, exactly as live teleop would at the clip's rate. The robot
results are scored with MuJoCo on the config's robot_xml:

- tracking: link error to the GMR-style targets of the config's IK JSON,
- limits: worst joint-range violation,
- floor: how far the soles drop below their first-frame stance level,
- self-collision: frames with robot-robot contacts and the deepest one,
- smoothness: RMS joint speed and acceleration,
- timing: wall time per retarget call (solver plus IPC for worker backends).

Example (teleop interpreter):

    .venv/bin/python scripts/compare_body_retargeters.py \\
        --clip data/pico/raw/walk_001.npz \\
        --config configs/teleop_zmq_28dof.yaml \\
        --config configs/teleop_zmq_frax_28dof.yaml
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from roboparty_teleop.config import body_processor_names, load_config, resolve_retargeter  # noqa: E402
from roboparty_teleop.contract import BODY_JOINT_NAMES  # noqa: E402
from roboparty_teleop.processors.body_alignment import LiveBodyAligner  # noqa: E402
from roboparty_teleop.processors.body_skeleton import build_skeleton  # noqa: E402
from roboparty_teleop.processors.pico_motion import CANONICAL_TO_PICO  # noqa: E402
from roboparty_teleop.processors.rp1_fk import resolve_rp1_layout  # noqa: E402
from roboparty_teleop.runner import _build_body_backend  # noqa: E402
from roboparty_teleop.runtime.frax_worker import GMRTargetMapper  # noqa: E402

# HHTools clips keep 19 of the 24 PICO joints; fill the rest from neighbours
# (none of them is a retarget target).
_FILL = {"Spine2": "Spine3", "Left_Collar": "Left_Shoulder", "Right_Collar": "Right_Shoulder",
         "Left_Hand": "Left_Wrist", "Right_Hand": "Right_Wrist"}


def load_clip(path: Path) -> tuple[np.ndarray, np.ndarray, float]:
    """(T, 24, 3) positions, (T, 24, 4) wxyz quaternions, frame rate."""

    with np.load(path, allow_pickle=False) as data:
        schema = str(data["schema_version"].item()) if "schema_version" in data.files else ""
        if schema == "pico_raw_v1":
            from roboparty_teleop.tools.pico_npz import estimate_framerate, load_raw_pico_clip

            clip = load_raw_pico_clip(path)
            rate = estimate_framerate(clip.timestamps_ns, fallback_hz=clip.poll_rate_hz)
            return clip.positions, clip.quaternions_wxyz, float(rate)
        if "bone_names" not in data.files:
            raise ValueError(f"{path}: neither a raw PICO NPZ nor an HHTools Motion NPZ")
        names = [CANONICAL_TO_PICO[str(n)] for n in data["bone_names"]]
        positions = np.asarray(data["positions"], dtype=np.float64)
        xyzw = np.asarray(data["quaternions"], dtype=np.float64)
        rate = float(data["framerate"].item())
    index = {name: i for i, name in enumerate(names)}
    order = [index.get(name, index.get(_FILL.get(name, ""), -1)) for name in BODY_JOINT_NAMES]
    if min(order) < 0:
        raise ValueError(f"{path}: cannot rebuild the 24 PICO joints from {names}")
    wxyz = np.concatenate([xyzw[..., 3:4], xyzw[..., :3]], axis=-1)
    return positions[:, order], wxyz[:, order], rate


class RobotScorer:
    """MuJoCo FK checks of one qpos against the GMR-style targets."""

    def __init__(self, robot_xml: str, ik_config: str, human_height: float, table: str) -> None:
        import mujoco

        self.mujoco = mujoco
        self.model = mujoco.MjModel.from_xml_path(str(robot_xml))
        self.data = mujoco.MjData(self.model)
        with open(ik_config, "r", encoding="utf-8") as stream:
            self.mapper = GMRTargetMapper(json.load(stream), human_height=human_height, table=table)
        body = lambda name: mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_BODY, name)  # noqa: E731
        self.link_ids = np.asarray([body(link) for link in self.mapper.links])
        if np.any(self.link_ids < 0):
            raise ValueError(f"{robot_xml} lacks some IK table links: {self.mapper.links}")
        self.pos_mask = self.mapper.pos_weights > 0
        self.rot_mask = self.mapper.rot_weights > 0
        self.ranges = self.model.jnt_range[1:].copy()
        self.sole_geoms = [
            g for g in range(self.model.ngeom)
            if self.model.geom_contype[g]
            and mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_BODY, int(self.model.geom_bodyid[g])).endswith("ankle_roll_link")
        ]

    def score(self, qpos: np.ndarray, poses: dict) -> dict[str, float]:
        mujoco, model, data = self.mujoco, self.model, self.data
        data.qpos[:] = qpos
        mujoco.mj_forward(model, data)
        target_pos, target_rot, _ = self.mapper.targets(poses)
        pos = data.xpos[self.link_ids]
        rot = data.xmat[self.link_ids].reshape(-1, 3, 3)
        pos_err = np.linalg.norm(pos - target_pos, axis=1)
        rel = np.einsum("nji,njk->nik", rot, target_rot)
        rot_err = np.degrees(np.arccos(np.clip((np.trace(rel, axis1=1, axis2=2) - 1) / 2, -1, 1)))
        q = qpos[7:]
        limit = float(np.max(np.maximum(self.ranges[:, 0] - q, q - self.ranges[:, 1]).clip(min=0.0)))
        soles = []
        for g in self.sole_geoms:
            axis = data.geom_xmat[g].reshape(3, 3)[:, 2]
            half, radius = model.geom_size[g][1], model.geom_size[g][0]
            center = data.geom_xpos[g]
            soles.append(min(center[2] + half * axis[2], center[2] - half * axis[2]) - radius)
        depth = 0.0
        contacts = 0
        for i in range(data.ncon):
            contact = data.contact[i]
            b1, b2 = model.geom_bodyid[contact.geom1], model.geom_bodyid[contact.geom2]
            if b1 == 0 or b2 == 0:  # world / floor
                continue
            contacts += 1
            depth = max(depth, -float(contact.dist))
        return {
            "pos_err": float(np.mean(pos_err[self.pos_mask])) if self.pos_mask.any() else 0.0,
            "pos_err_max": float(np.max(pos_err[self.pos_mask])) if self.pos_mask.any() else 0.0,
            "rot_err": float(np.mean(rot_err[self.rot_mask])) if self.rot_mask.any() else 0.0,
            "rot_err_max": float(np.max(rot_err[self.rot_mask])) if self.rot_mask.any() else 0.0,
            "limit": limit,
            "sole": float(min(soles)) if soles else float("nan"),
            "self_contacts": float(contacts),
            "self_depth": depth,
        }


_SHARED_KEYS = ("align_pelvis_xy_yaw", "min_link_height_m", "height_strategy", "height_bootstrap_frames")


def run_config(path: Path, positions: np.ndarray, quaternions: np.ndarray, rate: float) -> dict[str, Any]:
    config = load_config(path)
    names = body_processor_names(config.processors)
    if not names:
        raise ValueError(f"{path} has no RP1 body processor")
    name = names[0]
    options = dict(config.processor_options.get(name) or {})
    kind = resolve_retargeter(name, options)
    joint_names, _bodies = resolve_rp1_layout(target_robot=options.get("target_robot"), joint_count=options.get("joint_count"))
    robot_xml = str(options.get("robot_xml"))
    frax = dict(options.get("frax") or {})
    ik_config = str(frax.get("ik_config") or options.get("ik_config"))
    human_height = float(frax.get("human_height", options.get("actual_human_height", 1.75)))
    table = str(frax.get("ik_table", "ik_match_table2"))
    aligner_args = {key: options[key] for key in _SHARED_KEYS if key in options}
    if "height_bootstrap_frames" in aligner_args:  # RP1BodyProcessor's name for it
        aligner_args["bootstrap_frames"] = aligner_args.pop("height_bootstrap_frames")
    aligner = LiveBodyAligner(**aligner_args)
    skeleton = build_skeleton(options.pop("skeleton", None))
    for key in ("build_fk_reference", "capture_visualization", "visualization_required", "joint_count", *_SHARED_KEYS):
        options.pop(key, None)
    options["joint_names"] = joint_names
    backend = _build_body_backend(config, name=name, options=options)
    scorer = RobotScorer(robot_xml, ik_config, human_height, table)
    started = time.perf_counter()
    backend.start()
    startup_s = time.perf_counter() - started
    qs, scores, wall_ms, human, targets = [], [], [], [], []
    try:
        for k in range(len(positions)):
            body = {joint: [positions[k, j], quaternions[k, j]] for j, joint in enumerate(BODY_JOINT_NAMES)}
            if skeleton is not None:
                body = skeleton.process(body)
            aligned = aligner.process(body).poses
            t0 = time.perf_counter()
            qpos = np.asarray(backend.retarget(aligned), dtype=np.float64)
            wall_ms.append((time.perf_counter() - t0) * 1000.0)
            qs.append(qpos)
            scores.append(scorer.score(qpos, aligned))
            human.append([aligned[joint][0] for joint in BODY_JOINT_NAMES])
            targets.append(scorer.mapper.targets(aligned)[0])
    finally:
        backend.close()
    qs_arr = np.asarray(qs)
    joints = qs_arr[:, 7:]
    vel = np.diff(joints, axis=0) * rate
    acc = np.diff(joints, n=2, axis=0) * rate * rate
    column = lambda key: np.asarray([s[key] for s in scores])  # noqa: E731
    sole = column("sole")
    wall = np.asarray(wall_ms[1:]) if len(wall_ms) > 1 else np.asarray(wall_ms)
    return {
        "config": str(path),
        "retargeter": kind,
        "frames": len(qs),
        "startup_s": startup_s,
        "first_frame_ms": wall_ms[0],
        "step_ms_mean": float(wall.mean()),
        "step_ms_p95": float(np.percentile(wall, 95)),
        "step_ms_max": float(wall.max()),
        "pos_err_mm": 1000 * float(column("pos_err").mean()),
        "pos_err_max_mm": 1000 * float(column("pos_err_max").max()),
        "rot_err_deg": float(column("rot_err").mean()),
        "rot_err_max_deg": float(column("rot_err_max").max()),
        "limit_violation_rad": float(column("limit").max()),
        "sole_drop_mm": 1000 * float(max(0.0, sole[0] - sole.min())),
        "self_contact_frames": int((column("self_contacts") > 0).sum()),
        "self_depth_mm": 1000 * float(column("self_depth").max()),
        "joint_speed_rms": float(np.sqrt(np.mean(vel**2))) if len(vel) else 0.0,
        "joint_acc_rms": float(np.sqrt(np.mean(acc**2))) if len(acc) else 0.0,
        "joint_acc_max": float(np.abs(acc).max()) if len(acc) else 0.0,
        "qpos": qs_arr,
        # Per-frame series, for scripts/replay_retarget_viewer.py
        "robot_xml": robot_xml,
        "human": np.asarray(human),
        "targets": np.asarray(targets),
        "target_links": list(scorer.mapper.links),
        "sole_series": sole,
        "rot_err_series": column("rot_err_max"),
        "contact_series": column("self_contacts"),
        "step_ms_series": np.asarray(wall_ms),
    }


_ROWS = (
    ("startup_s", "startup (s)", "{:.1f}"),
    ("first_frame_ms", "first frame (ms)", "{:.1f}"),
    ("step_ms_mean", "step mean (ms)", "{:.2f}"),
    ("step_ms_p95", "step p95 (ms)", "{:.2f}"),
    ("step_ms_max", "step max (ms)", "{:.2f}"),
    ("pos_err_mm", "pos err mean (mm)", "{:.1f}"),
    ("pos_err_max_mm", "pos err max (mm)", "{:.1f}"),
    ("rot_err_deg", "rot err mean (deg)", "{:.2f}"),
    ("rot_err_max_deg", "rot err max (deg)", "{:.1f}"),
    ("limit_violation_rad", "limit violation (rad)", "{:.4f}"),
    ("sole_drop_mm", "sole below stance (mm)", "{:.1f}"),
    ("self_contact_frames", "self-contact frames", "{:d}"),
    ("self_depth_mm", "self-contact depth (mm)", "{:.1f}"),
    ("joint_speed_rms", "joint speed RMS (rad/s)", "{:.3f}"),
    ("joint_acc_rms", "joint acc RMS (rad/s^2)", "{:.2f}"),
    ("joint_acc_max", "joint acc max (rad/s^2)", "{:.1f}"),
)


def main(argv: list[str] | None = None) -> int:
    import os

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--clip", required=True, type=Path, help="raw PICO NPZ or HHTools Motion NPZ")
    parser.add_argument("--config", required=True, action="append", type=Path, help="teleop YAML (repeat)")
    parser.add_argument("--save-qpos", type=Path, help="write each config's (T, 35) qpos to this directory")
    parser.add_argument("--json", type=Path, help="write the metrics as JSON")
    args = parser.parse_args(argv)
    os.environ.setdefault("XR_SOURCE_MODE", "polling")
    os.environ.setdefault("RP1_ZMQ_ENDPOINT", "tcp://127.0.0.1:28799")
    positions, quaternions, rate = load_clip(args.clip)
    print(f"{args.clip}: {len(positions)} frames at {rate:.1f} Hz")
    results = [run_config(path, positions, quaternions, rate) for path in args.config]
    labels = [f"{Path(r['config']).stem} [{r['retargeter']}]" for r in results]
    width = max(26, *(len(label) + 2 for label in labels))
    print("".ljust(26) + "".join(label.rjust(width) for label in labels))
    for key, title, fmt in _ROWS:
        print(title.ljust(26) + "".join(fmt.format(r[key]).rjust(width) for r in results))
    if args.save_qpos:
        args.save_qpos.mkdir(parents=True, exist_ok=True)
        for r in results:
            np.save(args.save_qpos / f"{Path(r['config']).stem}_{r['retargeter']}.npy", r["qpos"])
    if args.json:
        args.json.write_text(
            json.dumps([{k: v for k, v in r.items() if not isinstance(v, np.ndarray)} for r in results], indent=2)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
