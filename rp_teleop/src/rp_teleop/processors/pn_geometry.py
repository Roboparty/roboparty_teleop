"""PN coordinate conversion and FK, evaluated in the owning solver worker."""

from collections.abc import Mapping
import math

import numpy as np

from ..contracts.frames import PN_BODY_NAMES, PN_BODY_PARENTS, PN_HAND_FINGERS
from ..contracts.targets import BodyPoints


NATIVE_TO_CANONICAL = np.asarray(((0., 0., 1.), (1., 0., 0.), (0., 1., 0.)))


def _quat(value):
    q = np.asarray(value, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError("PN quaternion must contain four finite values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError("PN quaternion must have non-zero norm")
    return q / norm


def _mul(left, right):
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return np.asarray((lw*rw-lx*rx-ly*ry-lz*rz,
                       lw*rx+lx*rw+ly*rz-lz*ry,
                       lw*ry-lx*rz+ly*rw+lz*rx,
                       lw*rz+lx*ry-ly*rx+lz*rw))


def _rotate(q, vector):
    q = _quat(q)
    pure = np.asarray((0., *np.asarray(vector, dtype=np.float64)))
    return _mul(_mul(q, pure), (q[0], -q[1], -q[2], -q[3]))[1:]


def native_pose_to_canonical(position_cm, rotation_wxyz):
    """Convert PN native (+X left,+Y up,+Z forward, cm) to ROS axes."""
    position = np.asarray(position_cm, dtype=np.float64).reshape(-1)
    if position.shape != (3,) or not np.all(np.isfinite(position)):
        raise ValueError("PN native position must contain three finite cm values")
    q = _quat(rotation_wxyz)
    return NATIVE_TO_CANONICAL @ position / 100.0, _quat((q[0], q[3], q[1], q[2]))


def _pose_parts(value):
    # PNJoints validates shape and finiteness at capture; workers use its pose_map.
    return np.asarray(value["position"], dtype=np.float64), _quat(value["wxyz"])


def world_from_local(joints: Mapping[str, object], *, position_scale=0.01,
                     parents: Mapping[str, str | None] | None = None,
                     native_axes=False):
    """Resolve local PN poses into world metres and canonical wxyz poses."""
    if not math.isfinite(float(position_scale)) or position_scale <= 0:
        raise ValueError("position_scale must be finite and positive")
    # A hand snapshot carries its own parent links.  Only the body adapter
    # supplies the fixed PN body graph explicitly.
    parent_map = dict(parents or {})
    for name, value in joints.items():
        parent_map.setdefault(name, value["parent"])
    resolved, visiting = {}, set()

    def resolve(name):
        if name in resolved:
            return resolved[name]
        if name in visiting or name not in joints:
            raise ValueError(f"missing or cyclic PN joint {name!r}")
        visiting.add(name)
        position, rotation = _pose_parts(joints[name])
        if native_axes:
            position, rotation = native_pose_to_canonical(position, rotation)
            scale = 1.0
        else:
            scale = float(position_scale)
        parent = parent_map.get(name)
        if parent is None:
            world_position, world_rotation = position * scale, rotation
        else:
            parent_position, parent_rotation = resolve(parent)
            world_position = parent_position + _rotate(parent_rotation, position * scale)
            world_rotation = _mul(parent_rotation, rotation)
        visiting.remove(name)
        resolved[name] = (world_position, _quat(world_rotation))
        return resolved[name]

    for name in joints:
        resolve(str(name))
    return resolved


def body_world_poses(poses: Mapping[str, object], *, local=False, position_scale=0.01,
                     native_axes=False):
    """Resolve PN body poses directly for preparation and IK."""
    if local:
        world = world_from_local(poses, position_scale=position_scale,
                                 parents=PN_BODY_PARENTS, native_axes=native_axes)
    else:
        world = {name: _pose_parts(value) for name, value in poses.items()}
    missing = sorted(set(PN_BODY_NAMES) - set(world))
    if missing:
        raise ValueError(f"PN body is missing joints: {missing}")
    return world


def hand_geometry(joints: Mapping[str, object], side: str, options=None):
    """Return solver six points and a physical, canonical wrist-local preview."""
    if side not in ("left", "right"):
        raise ValueError("hand side must be left or right")
    options = dict(options or {})
    root = side.capitalize() + "Hand"
    if root not in joints:
        raise ValueError(f"{root} missing")
    native_axes = bool(options.get("native_axes", False))
    # hand_demo's basis consumes PN-native wrist-local coordinates. Convert
    # only the display skeleton to canonical body axes after the shared FK.
    world = world_from_local(joints, position_scale=float(options.get("position_scale", 0.01)),
                             parents=None, native_axes=False)
    basis_value = options.get("basis", np.eye(3))
    # The live config may provide a distinct PN-native to RPHand basis for
    # each side.  Keep the functional adapter usable with one shared matrix
    # for tests and offline providers.
    if isinstance(basis_value, Mapping):
        basis_value = basis_value.get(side, np.eye(3))
    basis = np.asarray(basis_value, dtype=np.float64)
    if (basis.shape != (3, 3) or not np.allclose(basis @ basis.T, np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(basis), 1)):
        raise ValueError("PN hand basis must be a proper rotation")
    scale = float(options.get("scale", 1.0))
    lengths = np.asarray(options.get("tip_lengths", (0.025, 0.022, 0.025, 0.023, 0.020)), dtype=float)
    if (not math.isfinite(scale) or not 0 < scale < 10 or lengths.shape != (5,)
            or not np.all(np.isfinite(lengths)) or np.any(lengths <= 0)):
        raise ValueError("invalid PN hand scale or tip lengths")
    parents = {name: value["parent"] for name, value in joints.items()}
    # Keep the wrist as a world-space anchor before converting every point to
    # the wrist-local contract.  Using the world origin here only works for a
    # synthetic hand rooted at (0, 0, 0) and violates the six-point contract
    # for live PN frames.
    points = [world[root][0]]
    names, positions, skeleton_parents = [root], [world[root][0]], [None]
    for index, finger in enumerate(PN_HAND_FINGERS):
        chain = [] if finger == "Thumb" else [side.capitalize() + "InHand" + finger]
        chain += [root + finger + str(n) for n in (1, 2, 3)]
        if not all(name in world for name in chain):
            raise ValueError(f"PN hand is missing {finger} chain")
        previous = root
        for name in chain:
            names.append(name)
            positions.append(world[name][0])
            skeleton_parents.append(previous)
            previous = name
        distal = world[chain[-1]][0]
        children = [name for name, parent in parents.items() if parent == chain[-1]]
        if (len(children) == 1 and children[0] in world
                and children[0] not in parents.values()):
            tip = world[children[0]][0]
        else:
            _, rotation = world[chain[-1]]
            direction = 1.0 if side == "left" else -1.0
            tip = distal + _rotate(rotation, (direction * lengths[index], 0., 0.))
        points.append(tip)
        names.append(root + finger + "Tip")
        positions.append(tip)
        skeleton_parents.append(previous)
    wrist, wrist_rotation = world[root]
    inverse = (wrist_rotation[0], -wrist_rotation[1], -wrist_rotation[2], -wrist_rotation[3])
    local = np.asarray([_rotate(inverse, point - wrist) for point in points])
    values = local @ basis.T * scale
    flat = tuple(float(value) for value in values.reshape(-1))
    display = np.asarray([_rotate(inverse, point - wrist) for point in positions])
    if native_axes:
        display = display @ NATIVE_TO_CANONICAL.T
    skeleton = BodyPoints(tuple(names), tuple(map(tuple, display)), tuple(skeleton_parents), root)
    return flat, skeleton
