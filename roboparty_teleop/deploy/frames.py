"""Transport-neutral 35-D (or 31-D) reference-frame helpers."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


PAYLOAD_KEYS = ("root_position", "root_orientation", "joint_position")


def _finite(values: Sequence[float], name: str) -> list[float]:
    parsed = [float(value) for value in values]
    if not all(math.isfinite(value) for value in parsed):
        raise ValueError(f"{name} contains a non-finite value")
    return parsed


def normalize_quat_wxyz(quat: Sequence[float]) -> tuple[float, float, float, float]:
    values = _finite(quat, "quaternion")
    if len(values) != 4:
        raise ValueError("quaternion must contain 4 values")
    norm = math.sqrt(sum(value * value for value in values))
    if norm < 1e-8:
        return (1.0, 0.0, 0.0, 0.0)
    return (values[0] / norm, values[1] / norm, values[2] / norm, values[3] / norm)


def _hamilton_product_wxyz(
    quat0: Sequence[float],
    quat1: Sequence[float],
) -> tuple[float, float, float, float]:
    w0, x0, y0, z0 = quat0
    w1, x1, y1, z1 = quat1
    return (
        w0 * w1 - x0 * x1 - y0 * y1 - z0 * z1,
        w0 * x1 + x0 * w1 + y0 * z1 - z0 * y1,
        w0 * y1 - x0 * z1 + y0 * w1 + z0 * x1,
        w0 * z1 + x0 * y1 - y0 * x1 + z0 * w1,
    )


def quat_multiply_wxyz(
    quat0: Sequence[float],
    quat1: Sequence[float],
) -> tuple[float, float, float, float]:
    return _hamilton_product_wxyz(
        normalize_quat_wxyz(quat0),
        normalize_quat_wxyz(quat1),
    )


def quat_conjugate_wxyz(quat: Sequence[float]) -> tuple[float, float, float, float]:
    w, x, y, z = normalize_quat_wxyz(quat)
    return (w, -x, -y, -z)


def yaw_quat_wxyz(quat: Sequence[float]) -> tuple[float, float, float, float]:
    w, x, y, z = normalize_quat_wxyz(quat)
    yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    return (math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw))


def pitch_quat_wxyz(pitch: float) -> tuple[float, float, float, float]:
    half = 0.5 * float(pitch)
    return (math.cos(half), 0.0, math.sin(half), 0.0)


def apply_local_pitch_wxyz(
    quat: Sequence[float],
    pitch: float,
) -> tuple[float, float, float, float]:
    if pitch == 0.0:
        return normalize_quat_wxyz(quat)
    return quat_multiply_wxyz(quat, pitch_quat_wxyz(pitch))


def rotate_vector_wxyz(
    quat: Sequence[float],
    vector: Sequence[float],
) -> tuple[float, float, float]:
    q = normalize_quat_wxyz(quat)
    values = _finite(vector, "vector")
    if len(values) != 3:
        raise ValueError("vector must contain 3 values")
    qv = (0.0, values[0], values[1], values[2])
    rotated = _hamilton_product_wxyz(
        _hamilton_product_wxyz(q, qv),
        quat_conjugate_wxyz(q),
    )
    return (rotated[1], rotated[2], rotated[3])


def slerp_quat_wxyz(
    quat0: Sequence[float],
    quat1: Sequence[float],
    alpha: float,
) -> tuple[float, float, float, float]:
    q0 = list(normalize_quat_wxyz(quat0))
    q1 = list(normalize_quat_wxyz(quat1))
    t = min(1.0, max(0.0, float(alpha)))
    dot = sum(a * b for a, b in zip(q0, q1))
    if dot < 0.0:
        q1 = [-value for value in q1]
        dot = -dot
    if dot > 0.9995:
        return normalize_quat_wxyz([a + t * (b - a) for a, b in zip(q0, q1)])
    theta0 = math.acos(min(1.0, max(-1.0, dot)))
    sin_theta0 = math.sin(theta0)
    if abs(sin_theta0) < 1e-8:
        return normalize_quat_wxyz(q0)
    theta = theta0 * t
    s0 = math.sin(theta0 - theta) / sin_theta0
    s1 = math.sin(theta) / sin_theta0
    return normalize_quat_wxyz([s0 * a + s1 * b for a, b in zip(q0, q1)])


def payload_vector(payload: Mapping[str, Any] | None, *, joint_count: int) -> list[float] | None:
    if payload is None:
        return None
    try:
        root = _finite(payload["root_position"], "root_position")
        quat = list(normalize_quat_wxyz(payload["root_orientation"]))
        joints = _finite(payload["joint_position"], "joint_position")
    except (KeyError, TypeError, ValueError):
        return None
    if len(root) != 3 or len(joints) != joint_count:
        return None
    return root + quat + joints


def vector_payload(vector: Sequence[float], *, processor: str) -> dict[str, Any]:
    values = [float(value) for value in vector]
    if len(values) not in {31, 35}:
        raise ValueError("reference vector must contain 31 or 35 values")
    quat = list(normalize_quat_wxyz(values[3:7]))
    return {
        "processor": processor,
        "root_position": values[:3],
        "root_orientation": quat,
        "joint_position": values[7:],
    }


def interpolate_vector(
    previous: Sequence[float],
    target: Sequence[float],
    alpha: float,
) -> list[float]:
    if len(previous) != len(target):
        raise ValueError("interpolated reference frames must have equal length")
    t = min(1.0, max(0.0, float(alpha)))
    output = [(1.0 - t) * a + t * b for a, b in zip(previous, target)]
    output[3:7] = list(slerp_quat_wxyz(previous[3:7], target[3:7], t))
    return output


def align_live_vector(
    source: Sequence[float],
    *,
    source_origin: Sequence[float],
    transition_anchor: Sequence[float],
    alignment_delta: Sequence[float],
) -> list[float]:
    source = [float(value) for value in source]
    offset = (
        source[0] - float(source_origin[0]),
        source[1] - float(source_origin[1]),
        source[2] - float(source_origin[2]),
    )
    rotated = rotate_vector_wxyz(alignment_delta, offset)
    aligned = list(source)
    aligned[0] = rotated[0] + float(transition_anchor[0])
    aligned[1] = rotated[1] + float(transition_anchor[1])
    aligned[2] = source[2]
    aligned[3:7] = list(
        normalize_quat_wxyz(quat_multiply_wxyz(alignment_delta, source[3:7]))
    )
    return aligned


def match_quat_hemisphere(
    quat: Sequence[float],
    reference: Sequence[float],
) -> list[float]:
    values = list(normalize_quat_wxyz(quat))
    if sum(a * b for a, b in zip(values, normalize_quat_wxyz(reference))) < 0.0:
        return [-value for value in values]
    return values
