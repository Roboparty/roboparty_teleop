#!/usr/bin/env python3
"""Generate the spherized RP1 collision model used by the FRAX retargeter.

FRAX's floor and self-collision constraints work on spheres. This script
derives them from the capsule collision geoms in the teleop MJCF, so the
spheres stay consistent with the MuJoCo model:

- each capsule becomes evenly spaced spheres of the capsule radius,
- each foot becomes 8 spheres whose bottoms sit on the sole,
- ``base_link`` (no collision geom in the MJCF) gets spheres sized from its
  visual mesh bounds.

Self-collision link pairs are written next to the spheres. Pairs whose spheres
already overlap in the zero configuration are dropped, because a constraint
that is violated at rest would stay relaxed for the whole session.

Run with the teleop interpreter (needs mujoco and PyYAML):

    .venv/bin/python scripts/generate_rp1_frax_spheres.py
"""

from __future__ import annotations

import argparse
import math
from itertools import product
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_XML = PROJECT_ROOT / "assets/robots/rp1_description/mjcf/robot_28dof.teleop.xml"
DEFAULT_OUT = PROJECT_ROOT / "assets/frax/rp1_28dof_spheres.yml"

MAX_SPHERES_PER_CAPSULE = 5
# Foot: sole bottom at z = -0.045 in the ankle roll frame (capsules at z = -0.035,
# radius 0.01). Spheres of radius 0.02 centered 0.02 above the sole.
FOOT_RADIUS = 0.02
FOOT_X = (-0.07, 0.0, 0.07, 0.11)
FOOT_Y = (-0.02, 0.02)
FOOT_Z = -0.025
# base_link has no collision geom; its mesh spans x [-0.10, 0.02], y +-0.07,
# z [-0.11, 0.11] in the body frame.
BASE_SPHERES = (
    ((-0.04, 0.0, -0.045), 0.065),
    ((-0.04, 0.0, 0.045), 0.065),
)

_UPPER_ARM = ("shoulder_pitch", "shoulder_roll", "shoulder_yaw")
_FOREARM = ("elbow", "wrist_roll", "wrist_yaw", "wrist_pitch")
_THIGH = ("hip_pitch", "hip_roll", "hip_yaw", "knee")
_LEG = ("hip_yaw", "knee", "ankle_roll")
_TRUNK = ("base_link", "waist_roll_link", "waist_yaw_link")


def _links(side: str, names: tuple[str, ...]) -> list[str]:
    return [f"{side}_{name}_link" for name in names]


def _mirror(link: str) -> str:
    if link.startswith("left_"):
        return "right_" + link[len("left_"):]
    if link.startswith("right_"):
        return "left_" + link[len("right_"):]
    return link


def candidate_link_pairs() -> list[tuple[str, str]]:
    """Left-side pairs, mirrored, without duplicates (as in frax's G1 model)."""

    left = (
        [(a, b) for a in _links("left", _FOREARM) for b in _links("right", _UPPER_ARM + _FOREARM)]
        + [(a, b) for a in _links("left", _FOREARM) for b in _TRUNK]
        + [("left_shoulder_yaw_link", "waist_yaw_link")]
        + [(a, b) for a in _links("left", _FOREARM) for b in _links("left", _THIGH)]
        + [(a, b) for a in _links("left", _FOREARM) for b in _links("right", _THIGH)]
        + [("left_shoulder_yaw_link", b) for b in _links("left", ("hip_roll", "hip_yaw"))]
        + [(a, b) for a in _links("left", _LEG) for b in _links("right", _LEG)]
    )
    pairs: dict[tuple[str, str], None] = {}
    for a, b in left:
        for pair in ((a, b), (_mirror(a), _mirror(b))):
            pairs[tuple(sorted(pair))] = None
    return list(pairs)


def capsule_spheres(p0: np.ndarray, p1: np.ndarray, radius: float) -> list[tuple[np.ndarray, float]]:
    length = float(np.linalg.norm(p1 - p0))
    count = int(min(MAX_SPHERES_PER_CAPSULE, max(1, math.ceil(length / radius) + 1)))
    if count == 1:
        return [((p0 + p1) / 2.0, radius)]
    return [(p0 + (p1 - p0) * (i / (count - 1)), radius) for i in range(count)]


def build_spheres(xml: Path) -> dict[str, list[dict[str, object]]]:
    import mujoco

    model = mujoco.MjModel.from_xml_path(str(xml))
    spheres: dict[str, list[tuple[np.ndarray, float]]] = {}
    for geom in range(model.ngeom):
        if model.geom_contype[geom] == 0 and model.geom_conaffinity[geom] == 0:
            continue
        body = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, int(model.geom_bodyid[geom]))
        if body.endswith("_ankle_roll_link"):
            continue  # feet are handled below
        if int(model.geom_type[geom]) != int(mujoco.mjtGeom.mjGEOM_CAPSULE):
            raise ValueError(f"unsupported collision geom type on {body}: {model.geom_type[geom]}")
        radius = float(model.geom_size[geom][0])
        half = float(model.geom_size[geom][1])
        center = np.asarray(model.geom_pos[geom], dtype=np.float64)
        rotation = np.empty(9)
        mujoco.mju_quat2Mat(rotation, model.geom_quat[geom])
        axis = rotation.reshape(3, 3)[:, 2]
        spheres.setdefault(body, []).extend(
            capsule_spheres(center - half * axis, center + half * axis, radius)
        )
    for side in ("left", "right"):
        spheres[f"{side}_ankle_roll_link"] = [
            (np.array((x, y, FOOT_Z)), FOOT_RADIUS) for x, y in product(FOOT_X, FOOT_Y)
        ]
    spheres["base_link"] = [(np.asarray(c, dtype=np.float64), r) for c, r in BASE_SPHERES]
    return {
        link: [
            {"center": [round(float(v), 6) for v in c], "radius": round(float(r), 6)}
            for c, r in entries
        ]
        for link, entries in sorted(spheres.items())
    }


def rest_overlaps(xml: Path, spheres: dict, pairs: list[tuple[str, str]], margin: float) -> set[tuple[str, str]]:
    """Link pairs with any sphere pair closer than margin in the zero configuration."""

    import mujoco

    model = mujoco.MjModel.from_xml_path(str(xml))
    data = mujoco.MjData(model)
    mujoco.mj_kinematics(model, data)

    def world(link: str) -> list[tuple[np.ndarray, float]]:
        body = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, link)
        rot = data.xmat[body].reshape(3, 3)
        return [(data.xpos[body] + rot @ np.asarray(s["center"]), float(s["radius"])) for s in spheres[link]]

    bad = set()
    for a, b in pairs:
        for (pa, ra), (pb, rb) in product(world(a), world(b)):
            if np.linalg.norm(pa - pb) - ra - rb < margin:
                bad.add((a, b))
                break
    return bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--xml", type=Path, default=DEFAULT_XML)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--rest-margin", type=float, default=0.005,
                        help="drop pairs closer than this (m) in the zero configuration")
    args = parser.parse_args(argv)

    import yaml

    spheres = build_spheres(args.xml)
    pairs = candidate_link_pairs()
    missing = sorted({link for pair in pairs for link in pair} - set(spheres))
    if missing:
        raise SystemExit(f"self-collision pairs reference links without spheres: {missing}")
    dropped = rest_overlaps(args.xml, spheres, pairs, args.rest_margin)
    kept = [list(pair) for pair in pairs if pair not in dropped]
    document = {
        "source_mjcf": str(args.xml.relative_to(PROJECT_ROOT)) if args.xml.is_relative_to(PROJECT_ROOT) else str(args.xml),
        "collision_spheres": spheres,
        "self_collision_link_pairs": kept,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    header = "# Generated by scripts/generate_rp1_frax_spheres.py. Do not edit by hand.\n"
    args.out.write_text(header + yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    total = sum(len(v) for v in spheres.values())
    print(f"wrote {args.out}: {total} spheres on {len(spheres)} links, "
          f"{len(kept)} self-collision link pairs ({len(dropped)} dropped as touching at rest: "
          f"{sorted(dropped)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
