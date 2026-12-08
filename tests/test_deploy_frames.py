from __future__ import annotations

import math

import pytest

from roboparty_teleop.deploy.frames import (
    apply_local_pitch_wxyz,
    pitch_quat_wxyz,
    rotate_vector_wxyz,
)


def _yaw_quat(yaw: float) -> tuple[float, float, float, float]:
    return (math.cos(yaw / 2.0), 0.0, 0.0, math.sin(yaw / 2.0))


def test_rotate_vector_preserves_small_translation_length():
    vector = (0.001, -0.002, 0.0003)
    rotated = rotate_vector_wxyz(_yaw_quat(0.731), vector)

    assert math.sqrt(sum(value * value for value in rotated)) == pytest.approx(
        math.sqrt(sum(value * value for value in vector)),
        rel=1e-12,
        abs=1e-12,
    )


def test_rotate_vector_matches_arbitrary_yaw():
    yaw = 0.731
    vector = (0.003, -0.004, 0.012)
    cosine, sine = math.cos(yaw), math.sin(yaw)
    expected = (
        cosine * vector[0] - sine * vector[1],
        sine * vector[0] + cosine * vector[1],
        vector[2],
    )

    assert rotate_vector_wxyz(_yaw_quat(yaw), vector) == pytest.approx(
        expected,
        rel=1e-12,
        abs=1e-12,
    )


def test_local_pitch_rotates_body_x_toward_world_z():
    pitch = -0.05
    assert pitch_quat_wxyz(pitch) == pytest.approx(
        (math.cos(0.5 * pitch), 0.0, math.sin(0.5 * pitch), 0.0)
    )
    identity = (1.0, 0.0, 0.0, 0.0)
    assert apply_local_pitch_wxyz(identity, pitch) == pytest.approx(pitch_quat_wxyz(pitch))
    assert apply_local_pitch_wxyz(identity, 0.0) == identity


def test_rotate_vector_keeps_zero_vector_zero():
    assert rotate_vector_wxyz(_yaw_quat(-1.234), (0.0, 0.0, 0.0)) == (
        0.0,
        0.0,
        0.0,
    )
