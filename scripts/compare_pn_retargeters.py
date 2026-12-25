#!/usr/bin/env python3
"""Replay one PN-Link clip through the old rp_teleop and new pn_mink retargeters.

The old ``rp_teleop`` (Python 3.10 venv) and this repository (Python 3.12 venv)
cannot share an interpreter, so each side replays the clip in its own process
with its own FK and solver, and ``compare`` lines the results up frame by frame.

Clips use the JSONL replay format of ``PNLinkPollingSource(provider="jsonl")``:
one object per line with ``timestamp_ns`` and either ``local_joints`` (SDK local
records, as written by ``scripts/record_pnlink_jsonl.py``) or ``world_poses``.

    # synthetic smoke clip (real A/B needs a recorded clip)
    .venv/bin/python scripts/compare_pn_retargeters.py synth --out /tmp/pn_synth.jsonl
    # both sides plus the comparison
    .venv/bin/python scripts/compare_pn_retargeters.py ab --clip /tmp/pn_synth.jsonl \\
        --old-python ../roboparty_teleop/rp_teleop/.venv/bin/python --workdir /tmp/pn_ab

Both pipelines lower the published root after IK and before A/X alignment: the
old one by ``root_z_offset_m`` from its ``configs/processors/pn.yaml``, the new one
by ``deploy.publish_root_height_offset`` from ``configs/teleop_ros2_pnlink_28dof.yaml``.
``compare`` reports the raw solver difference and the published (offset-applied) one.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BODY_TIMEOUT_S = 1.0  # same body timeout the old PN demo config uses for resets
NATIVE_TO_CANONICAL = np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])


# ---------------------------------------------------------------------------
# quaternion helpers (wxyz), numpy only so every interpreter can run them
# ---------------------------------------------------------------------------

def _qmul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ])


def _qconj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]])


def _qrot(q, v):
    return _qmul(_qmul(q, np.array([0.0, *v])), _qconj(q))[1:]


def _qaxis(axis, angle):
    axis = np.asarray(axis, dtype=float)
    return np.array([math.cos(angle / 2.0), *(math.sin(angle / 2.0) * axis)])


# ---------------------------------------------------------------------------
# synth
# ---------------------------------------------------------------------------

PN_PARENTS = {
    "Hips": None, "RightUpLeg": "Hips", "RightLeg": "RightUpLeg", "RightFoot": "RightLeg",
    "LeftUpLeg": "Hips", "LeftLeg": "LeftUpLeg", "LeftFoot": "LeftLeg",
    "Spine": "Hips", "Spine1": "Spine", "Spine2": "Spine1", "Neck": "Spine2",
    "Neck1": "Neck", "Head": "Neck1",
    "RightShoulder": "Spine2", "RightArm": "RightShoulder", "RightForeArm": "RightArm",
    "RightHand": "RightForeArm",
    "LeftShoulder": "Spine2", "LeftArm": "LeftShoulder", "LeftForeArm": "LeftArm",
    "LeftHand": "LeftForeArm",
}


def _default_calibration() -> Path:
    return PROJECT_ROOT / "assets" / "pn" / "pn_axis_to_rp1_28dof_current.json"


def synth_clip(calibration: Path, seconds: float, rate_hz: float) -> list[dict]:
    """Arm swings, elbow and knee bends and hip sway as PN-native local records.

    Motion is applied to local rotations, so bone lengths stay fixed and both
    sides' local-to-world FK is exercised exactly as with SDK data.
    """

    cal = json.loads(Path(calibration).read_text(encoding="utf-8"))
    tpose = {name: (np.asarray(p, float), np.asarray(q, float) / np.linalg.norm(q))
             for name, (p, q) in cal["source_calibration"]["source_tpose_world"].items()}
    local = {}
    for name, parent in PN_PARENTS.items():
        pos, quat = tpose[name]
        if parent is None:
            local[name] = (pos.copy(), quat.copy())
        else:
            ppos, pquat = tpose[parent]
            inv = _qconj(pquat)
            local[name] = (_qrot(inv, pos - ppos), _qmul(inv, quat))

    def world_delta(name, delta):
        # Rotate a joint's subtree by ``delta`` given in world axes at T-pose.
        parent = PN_PARENTS[name]
        pq = tpose[parent][1] if parent else np.array([1.0, 0.0, 0.0, 0.0])
        return _qmul(_qmul(_qconj(pq), delta), pq)

    frames = []
    count = int(round(seconds * rate_hz))
    for i in range(count):
        t = i / rate_hz
        ph = 2.0 * math.pi * 0.5 * t
        knee = 0.4 * (1.0 - math.cos(ph / 2.0)) / 2.0
        deltas = {
            "LeftArm": _qaxis([1, 0, 0], -0.3 - 0.4 * math.sin(ph)),
            "RightArm": _qaxis([1, 0, 0], 0.3 + 0.4 * math.sin(ph + 0.5)),
            "LeftForeArm": _qaxis([0, 0, 1], -0.5 * (1.0 - math.cos(ph))),
            "RightForeArm": _qaxis([0, 0, 1], 0.5 * (1.0 - math.cos(ph + 0.7))),
            "Spine1": _qaxis([0, 1, 0], 0.12 * math.sin(ph / 2.0)),
            "LeftUpLeg": _qaxis([0, 1, 0], -knee / 2.0),
            "RightUpLeg": _qaxis([0, 1, 0], -knee / 2.0),
            "LeftLeg": _qaxis([0, 1, 0], knee),
            "RightLeg": _qaxis([0, 1, 0], knee),
        }
        records = []
        for name, parent in PN_PARENTS.items():
            pos, quat = local[name]
            pos = pos.copy()
            if name == "Hips":
                quat = _qmul(_qaxis([0, 0, 1], 0.15 * math.sin(ph / 3.0)), quat)
                pos = pos + np.array([0.0, 0.03 * math.sin(ph / 2.0), -0.08 * knee])
            elif name in deltas:
                quat = _qmul(world_delta(name, deltas[name]), quat)
            # canonical metres -> PN native centimetres, as the SDK reports them
            native_pos = NATIVE_TO_CANONICAL.T @ pos / 0.01
            native_quat = np.array([quat[0], quat[2], quat[3], quat[1]])
            records.append({
                "name": name,
                "position": [round(float(v), 6) for v in native_pos],
                "quaternion_wxyz": [round(float(v), 9) for v in native_quat],
                "parent": parent,
            })
        frames.append({
            "timestamp_ns": int(round(t * 1e9)) + 1,
            "local_joints": records,
            "native_axes": True,
            "position_scale": 0.01,
        })
    return frames


# ---------------------------------------------------------------------------
# run (one side per interpreter)
# ---------------------------------------------------------------------------

def load_clip(path: Path) -> list[dict]:
    frames = []
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            text = line.strip()
            if text:
                frame = json.loads(text)
                if not isinstance(frame, dict) or "timestamp_ns" not in frame:
                    raise ValueError(f"{path}: every line needs an object with timestamp_ns")
                frames.append(frame)
    if not frames:
        raise ValueError(f"{path}: clip is empty")
    return frames


NEW_PN_CONFIG = PROJECT_ROOT / "configs" / "teleop_ros2_pnlink_28dof.yaml"


def new_publish_root_height_offset(config: Path = NEW_PN_CONFIG) -> float:
    """Root height offset the new PN-Link launch config applies before A/X alignment."""
    import yaml

    doc = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    return float((doc.get("deploy") or {}).get("publish_root_height_offset", 0.0))


class _NewSide:
    name = "new"

    def __init__(self, calibration: Path | None, robot_xml: Path | None) -> None:
        sys.path.insert(0, str(PROJECT_ROOT))
        from roboparty_teleop.paths import DEFAULT_PN_CALIBRATION
        from roboparty_teleop.processors.pn_mink import PNMinkCoreSolver
        from roboparty_teleop.sources.pnlink import PN_BODY_JOINT_NAMES, pn_local_to_world_fk

        self.calibration = Path(calibration or DEFAULT_PN_CALIBRATION)
        self.solver = PNMinkCoreSolver(self.calibration, robot_xml=robot_xml)
        self._fk = pn_local_to_world_fk
        self._names = PN_BODY_JOINT_NAMES
        self.root_z_offset_m = new_publish_root_height_offset()

    def world(self, frame: dict) -> dict:
        records = frame.get("local_joints", frame.get("joints"))
        if records is None:
            return {k: [np.asarray(p, float), np.asarray(q, float)] for k, (p, q) in frame["world_poses"].items()}
        world = self._fk(records, position_scale=float(frame.get("position_scale", 0.01)),
                         native_axes=bool(frame.get("native_axes", True)))
        return {name: [world[name][0], world[name][1]] for name in self._names}


class _OldSide:
    name = "old"

    def __init__(self, calibration: Path | None, robot_xml: Path | None) -> None:
        import rp_teleop
        from rp_teleop.processors.pn_geometry import body_world_poses
        from rp_teleop.processors.pn_solver import PNRetargeter

        project = Path(rp_teleop.__file__).resolve().parents[2]
        processors = project / "configs" / "processors"
        config = {}
        try:
            import yaml
            config = yaml.safe_load((processors / "pn.yaml").read_text(encoding="utf-8")) or {}
        except (ImportError, OSError):
            pass
        self.calibration = Path(calibration or processors / config.get(
            "calibration", "pn/pn_axis_to_rp1_28dof_current.json"))
        xml = robot_xml or (processors / config.get(
            "robot_xml", "../../assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml"))
        self.solver = PNRetargeter(self.calibration, model_path=xml)
        self._world = body_world_poses
        self.root_z_offset_m = float(config.get("root_z_offset_m", 0.0))

    def world(self, frame: dict) -> dict:
        records = frame.get("local_joints", frame.get("joints"))
        if records is None:
            poses = {k: {"position": p, "wxyz": q} for k, (p, q) in frame["world_poses"].items()}
            return self._world(poses, local=False)
        if isinstance(records, dict):
            records = [{"name": k, **v} for k, v in records.items()]
        poses = {r["name"]: {"position": r["position"], "wxyz": r["quaternion_wxyz"],
                             "parent": r.get("parent")} for r in records}
        world = self._world(poses, local=True,
                            position_scale=float(frame.get("position_scale", 0.01)),
                            native_axes=bool(frame.get("native_axes", True)))
        return {name: [np.asarray(p), np.asarray(q)] for name, (p, q) in world.items()}


def run_side(side: str, clip: Path, out: Path, calibration: Path | None, robot_xml: Path | None) -> dict:
    runner = (_NewSide if side == "new" else _OldSide)(calibration, robot_xml)
    import mujoco

    frames = load_clip(clip)
    qpos = np.full((len(frames), 35), np.nan)
    world_poses = np.full((len(frames), len(PN_PARENTS), 7), np.nan)
    solve_ms = np.full(len(frames), np.nan)
    restarts = np.zeros(len(frames), dtype=bool)
    errors: list[str] = []
    resets = 0
    previous_ns = None
    for i, frame in enumerate(frames):
        stamp = int(frame["timestamp_ns"])
        gap = None if previous_ns is None else (stamp - previous_ns) / 1e9
        if gap is not None and not 0.0 <= gap <= BODY_TIMEOUT_S:
            runner.solver.reset()
            resets += 1
            gap = None
        restarts[i] = gap is None
        dt = 0.02 if gap is None else min(0.1, max(0.001, gap))
        previous_ns = stamp
        started = time.perf_counter()
        try:
            world = runner.world(frame)
            for j, name in enumerate(PN_PARENTS):
                world_poses[i, j, :3], world_poses[i, j, 3:] = world[name][0], world[name][1]
            qpos[i] = runner.solver.retarget(world, dt=dt, source_time_s=stamp / 1e9)
        except Exception as exc:  # solver rolls back; keep replaying like the live worker
            if len(errors) < 20:
                errors.append(f"frame {i}: {type(exc).__name__}: {exc}")
            continue
        finally:
            solve_ms[i] = (time.perf_counter() - started) * 1000.0
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        out,
        qpos=qpos,
        timestamps_ns=np.array([int(f["timestamp_ns"]) for f in frames], dtype=np.int64),
        solve_ms=solve_ms,
        world_poses=world_poses,
        restarts=restarts,
        joint_names=np.array(runner.solver.joint_names),
        meta=json.dumps({
            "side": side,
            "python": sys.version.split()[0],
            "mujoco": mujoco.__version__,
            "calibration": str(runner.calibration),
            "root_z_offset_m": runner.root_z_offset_m,
            "resets": resets,
            "failed_frames": int(np.isnan(qpos[:, 0]).sum()),
            "errors": errors,
        }),
    )
    return {"side": side, "frames": len(frames), "failed": int(np.isnan(qpos[:, 0]).sum())}


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------

def _quat_angle_deg(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    dot = np.abs(np.sum(a * b, axis=-1)) / (np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1))
    return np.degrees(2.0 * np.arccos(np.clip(dot, -1.0, 1.0)))


def _side_metrics(q: np.ndarray, t_ns: np.ndarray, solve_ms: np.ndarray, warmup: np.ndarray) -> dict:
    ok = ~np.isnan(q[:, 0])
    dt = np.diff(t_ns) / 1e9
    both = ok[1:] & ok[:-1] & (dt > 0) & ~warmup[1:]
    speed = np.abs(np.diff(q[:, 7:], axis=0))[both] / dt[both, None] if both.any() else np.zeros((0, 28))
    timed = solve_ms[~np.isnan(solve_ms)]
    return {
        "failed_frames": int((~ok).sum()),
        "max_joint_speed_rad_s": float(speed.max()) if speed.size else 0.0,
        "solve_ms_mean": float(timed.mean()) if timed.size else 0.0,
        "solve_ms_p95": float(np.percentile(timed, 95)) if timed.size else 0.0,
    }


def _warmup_mask(t_ns: np.ndarray, restarts: np.ndarray, warmup_s: float) -> np.ndarray:
    """Frames within ``warmup_s`` of a (re)start, where both solvers converge from idle."""

    mask = np.zeros(len(t_ns), dtype=bool)
    for start in np.nonzero(restarts)[0]:
        mask |= (np.arange(len(t_ns)) >= start) & (t_ns - t_ns[start] < warmup_s * 1e9)
    return mask


def compare(old_path: Path, new_path: Path, top: int = 8, warmup_s: float = 0.5) -> dict:
    old, new = np.load(old_path), np.load(new_path)
    if not np.array_equal(old["timestamps_ns"], new["timestamps_ns"]):
        raise ValueError("the two runs did not replay the same clip")
    if list(old["joint_names"]) != list(new["joint_names"]):
        raise ValueError("joint order differs between the two runs")
    names = [str(n) for n in new["joint_names"]]
    old_meta, new_meta = json.loads(str(old["meta"])), json.loads(str(new["meta"]))
    qa, qb = old["qpos"], new["qpos"]
    warmup = _warmup_mask(new["timestamps_ns"], old["restarts"] | new["restarts"], warmup_s)
    both = ~np.isnan(qa[:, 0]) & ~np.isnan(qb[:, 0]) & ~warmup
    fk_ok = ~np.isnan(old["world_poses"][:, 0, 0]) & ~np.isnan(new["world_poses"][:, 0, 0])
    wa, wb = old["world_poses"][fk_ok], new["world_poses"][fk_ok]
    report = {
        "frames": int(len(qa)),
        "warmup_s": warmup_s,
        "warmup_frames": int(warmup.sum()),
        "compared_frames": int(both.sum()),
        "fk": {
            "position_max_mm": float(np.linalg.norm(wa[..., :3] - wb[..., :3], axis=-1).max() * 1000) if fk_ok.any() else None,
            "orientation_max_deg": float(_quat_angle_deg(wa[..., 3:], wb[..., 3:]).max()) if fk_ok.any() else None,
        },
        "sides": {
            "old": {**_side_metrics(qa, old["timestamps_ns"], old["solve_ms"], warmup),
                    **{k: old_meta[k] for k in ("python", "mujoco", "calibration", "root_z_offset_m", "resets", "errors")}},
            "new": {**_side_metrics(qb, new["timestamps_ns"], new["solve_ms"], warmup),
                    **{k: new_meta[k] for k in ("python", "mujoco", "calibration", "root_z_offset_m", "resets", "errors")}},
        },
    }
    if not both.any():
        return report
    a, b = qa[both], qb[both]
    joint = np.degrees(np.abs(a[:, 7:] - b[:, 7:]))
    per_joint = [
        {"joint": names[j], "rms_deg": float(np.sqrt(np.mean(joint[:, j] ** 2))),
         "p95_deg": float(np.percentile(joint[:, j], 95)), "max_deg": float(joint[:, j].max())}
        for j in range(joint.shape[1])
    ]
    per_joint.sort(key=lambda item: item["max_deg"], reverse=True)
    root = np.linalg.norm(a[:, :3] - b[:, :3], axis=1)
    offset = old_meta["root_z_offset_m"] - new_meta["root_z_offset_m"]
    published = b[:, :3].copy()
    published_old = a[:, :3].copy()
    published_old[:, 2] += old_meta["root_z_offset_m"]
    published[:, 2] += new_meta["root_z_offset_m"]
    report["joints_deg"] = {
        "rms": float(np.sqrt(np.mean(joint ** 2))),
        "p95": float(np.percentile(joint, 95)),
        "max": float(joint.max()),
        "worst": per_joint[:top],
    }
    report["root"] = {
        "raw_position_rms_m": float(np.sqrt(np.mean(root ** 2))),
        "raw_position_max_m": float(root.max()),
        "published_position_max_m": float(np.linalg.norm(published_old - published, axis=1).max()),
        "published_z_offset_difference_m": float(offset),
        "orientation_max_deg": float(_quat_angle_deg(a[:, 3:7], b[:, 3:7]).max()),
    }
    return report


def print_report(report: dict) -> None:
    print(f"frames: {report['frames']}  warm-up skipped: {report['warmup_frames']} "
          f"(first {report['warmup_s']:.2f} s after each start)  compared: {report['compared_frames']}")
    fk = report["fk"]
    if fk["position_max_mm"] is not None:
        print(f"source FK old vs new: position max {fk['position_max_mm']:.4f} mm  "
              f"orientation max {fk['orientation_max_deg']:.4f} deg")
    for side in ("old", "new"):
        s = report["sides"][side]
        print(f"[{side}] python {s['python']} mujoco {s['mujoco']} failed {s['failed_frames']} "
              f"resets {s['resets']} max joint speed after warm-up {s['max_joint_speed_rad_s']:.2f} rad/s "
              f"solve {s['solve_ms_mean']:.2f} ms mean / {s['solve_ms_p95']:.2f} ms p95 "
              f"root_z_offset {s['root_z_offset_m']:+.3f} m")
        for error in s["errors"][:3]:
            print(f"    {error}")
    if "joints_deg" not in report:
        print("no frame solved on both sides after warm-up")
        return
    j, r = report["joints_deg"], report["root"]
    print(f"joint |old-new| deg: rms {j['rms']:.3f}  p95 {j['p95']:.3f}  max {j['max']:.3f}")
    for item in j["worst"]:
        print(f"    {item['joint']:<28} rms {item['rms_deg']:7.3f}  p95 {item['p95_deg']:7.3f}  max {item['max_deg']:7.3f}")
    print(f"root raw position rms {r['raw_position_rms_m'] * 1000:.2f} mm  max {r['raw_position_max_m'] * 1000:.2f} mm  "
          f"orientation max {r['orientation_max_deg']:.3f} deg")
    print(f"root published position max {r['published_position_max_m'] * 1000:.2f} mm "
          f"(z offset old-new {r['published_z_offset_difference_m'] * 1000:+.1f} mm)")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("synth", help="write a synthetic PN-native local-joint clip")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--rate-hz", type=float, default=100.0)
    p.add_argument("--calibration", type=Path, default=_default_calibration())

    p = sub.add_parser("run", help="replay a clip through one side (use that side's interpreter)")
    p.add_argument("--side", required=True, choices=("old", "new"))
    p.add_argument("--clip", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--calibration", type=Path)
    p.add_argument("--robot-xml", type=Path)

    p = sub.add_parser("compare", help="compare two run outputs")
    p.add_argument("old", type=Path)
    p.add_argument("new", type=Path)
    p.add_argument("--json", type=Path)
    p.add_argument("--warmup-s", type=float, default=0.5)

    p = sub.add_parser("ab", help="run both sides and compare")
    p.add_argument("--clip", required=True, type=Path)
    p.add_argument("--old-python", required=True, type=Path, help="rp_teleop venv interpreter")
    p.add_argument("--workdir", required=True, type=Path)
    p.add_argument("--json", type=Path)
    p.add_argument("--warmup-s", type=float, default=0.5)

    args = parser.parse_args(argv)
    if args.command == "synth":
        frames = synth_clip(args.calibration, args.seconds, args.rate_hz)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8") as stream:
            for frame in frames:
                stream.write(json.dumps(frame, separators=(",", ":")) + "\n")
        print(f"wrote {len(frames)} frames to {args.out}")
        return 0
    if args.command == "run":
        print(json.dumps(run_side(args.side, args.clip, args.out, args.calibration, args.robot_xml)))
        return 0
    if args.command == "compare":
        report = compare(args.old, args.new, warmup_s=args.warmup_s)
    else:
        args.workdir.mkdir(parents=True, exist_ok=True)
        script = str(Path(__file__).resolve())
        clip = str(args.clip.resolve())
        for side, python in (("old", str(args.old_python)), ("new", sys.executable)):
            subprocess.run([python, script, "run", "--side", side, "--clip", clip,
                            "--out", str(args.workdir / f"{side}.npz")], check=True)
        report = compare(args.workdir / "old.npz", args.workdir / "new.npz", warmup_s=args.warmup_s)
    print_report(report)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
