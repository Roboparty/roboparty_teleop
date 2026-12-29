"""Skeleton normalization methods and how the body channel uses them."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from roboparty_teleop.config import load_config
from roboparty_teleop.config_schema import build_config_json_schema
from roboparty_teleop.contract import (
    BODY_JOINT_NAMES,
    BodyState,
    PoseState,
    TeleopFrame,
    TeleopValidationError,
)
from roboparty_teleop.processors import RP1BodyProcessor
from roboparty_teleop.processors.body_skeleton import SKELETON_METHODS, build_skeleton
from roboparty_teleop.processors.pico_motion import PICO_PARENT_INDICES
from roboparty_teleop.runner import build_processors

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "configs/rp1_deploy/teleop_ros2_28dof.yaml"
BONES = [(child, parent) for child, parent in enumerate(PICO_PARENT_INDICES) if parent >= 0]
LEGS = [4, 5, 7, 8]


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")


def _body(size: float = 1.0, seed: int = 0) -> dict[str, list[list[float]]]:
    """A random but plausible pose: 0.4 m leg bones, other bones 0.05 to 0.3 m."""

    rng = np.random.default_rng(seed)
    points = np.zeros((24, 3))
    points[0] = (0.3, -0.2, -0.7)
    lengths = np.random.default_rng(99).uniform(0.05, 0.3, 24)
    lengths[LEGS] = 0.4
    for child, parent in BONES:
        direction = rng.normal(size=3)
        points[child] = points[parent] + size * lengths[child] * direction / np.linalg.norm(direction)
    quats = rng.normal(size=(24, 4))
    return {name: [points[i].tolist(), quats[i].tolist()] for i, name in enumerate(BODY_JOINT_NAMES)}


def _positions(body) -> np.ndarray:
    return np.array([body[name][0] for name in BODY_JOINT_NAMES])


def _lengths(points: np.ndarray) -> np.ndarray:
    return np.array([np.linalg.norm(points[c] - points[p]) for c, p in BONES])


def _leg(points: np.ndarray) -> float:
    return sum(np.linalg.norm(points[j] - points[PICO_PARENT_INDICES[j]]) for j in LEGS) / 2


@pytest.mark.parametrize("method", SKELETON_METHODS)
@pytest.mark.parametrize("size", [0.85, 1.1])
def test_every_method_reaches_the_standard_leg_and_keeps_rotations(method, size):
    body = _body(size)
    out = build_skeleton(method).process(body)
    assert _leg(_positions(out)) == pytest.approx(0.794)
    assert _positions(out)[0] == pytest.approx(_positions(body)[0] * 0.794 / (0.8 * size))
    assert all(out[name][1] == body[name][1] for name in BODY_JOINT_NAMES)


def test_uniform_scale_keeps_the_operators_proportions():
    body = _body(1.1)
    out = build_skeleton("uniform_scale").process(body)
    assert _positions(out) == pytest.approx(_positions(body) * 0.794 / 0.88)


def test_standard_bones_gives_any_operator_the_template_lengths_and_keeps_directions():
    template = json.loads((ROOT / "assets/pico/standard_skeleton.json").read_text())["bone_length_m"]
    expected = [template[BODY_JOINT_NAMES[child]] for child, _ in BONES]
    for size in (0.85, 1.1):
        body = _body(size, seed=3)
        before, after = _positions(body), _positions(build_skeleton("standard_bones").process(body))
        assert _lengths(after) == pytest.approx(expected, rel=1e-3)
        for child, parent in BONES:
            a, b = before[child] - before[parent], after[child] - after[parent]
            assert a @ b == pytest.approx(np.linalg.norm(a) * np.linalg.norm(b))


def test_standard_bones_refuses_clips_that_repeat_missing_joints():
    body = _body()
    body["Spine2"] = body["Spine3"]
    with pytest.raises(ValueError, match="needs all 24 PICO joints"):
        build_skeleton("standard_bones").process(body)


@pytest.mark.parametrize("method", SKELETON_METHODS)
def test_scale_is_fixed_on_the_first_usable_frame(method):
    skeleton = build_skeleton(method)
    broken = {name: [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]] for name in BODY_JOINT_NAMES}
    with pytest.raises(ValueError, match="implausible PICO leg length"):
        skeleton.process(broken)
    assert skeleton.scale is None
    skeleton.process(_body(1.0))
    with pytest.raises(ValueError, match="restart the program"):
        skeleton.process(_body(1.1, seed=1))
    skeleton.process(_body(1.0, seed=2))
    assert skeleton.scale == pytest.approx(0.794 / 0.8)


def test_options_and_template_are_checked(tmp_path):
    assert build_skeleton(None) is None and build_skeleton("none") is None
    assert build_skeleton({"method": "uniform_scale", "leg_length_m": 0.8}).leg_length_m == 0.8
    with pytest.raises(ValueError, match="method must be one of"):
        build_skeleton("smpl")
    with pytest.raises(ValueError, match="need a method"):
        build_skeleton({"leg_length_m": 0.8})
    with pytest.raises(TypeError):
        build_skeleton({"method": "uniform_scale", "template": "x.json"})
    short = tmp_path / "short.json"
    short.write_text(json.dumps({"bone_length_m": {"Left_Knee": 0.4}}))
    with pytest.raises(ValueError, match="23 bones"):
        build_skeleton({"method": "standard_bones", "template": str(short)})


class _Recorder:
    def retarget(self, poses):
        self.poses = poses
        return np.r_[np.zeros(3), 1.0, np.zeros(3 + 28)]

    def scaled_human_poses(self, poses):
        return poses


def _frame(body) -> TeleopFrame:
    poses = tuple(PoseState(tuple(body[name][0]), tuple(body[name][1])) for name in BODY_JOINT_NAMES)
    return TeleopFrame(timestamp_ns=1, body=BodyState(poses, 1), sequence=1, received_timestamp_ns=1)


@pytest.mark.parametrize("method, leg", [("none", 0.88), ("uniform_scale", 0.794), ("standard_bones", 0.794)])
def test_body_processor_normalizes_before_grounding(method, leg):
    backend = _Recorder()
    processor = RP1BodyProcessor(backend, skeleton=method, joint_count=28, min_link_height_m=-0.015)
    processor.process(_frame(_body(1.1)))
    points = _positions(backend.poses)
    assert _leg(points) == pytest.approx(leg)
    assert points[:, 2].min() == pytest.approx(-0.015)


@pytest.mark.parametrize("method", SKELETON_METHODS)
def test_viewer_keeps_the_raw_pico_body(method):
    body = _body(1.1)
    processor = RP1BodyProcessor(
        _Recorder(), skeleton=method, joint_count=28, capture_visualization=True,
        reference_builder=lambda _qpos, _frame: {
            "body_position": np.zeros((1, 3)), "body_orientation": np.array([[1.0, 0.0, 0.0, 0.0]]),
            "metadata": {"body_names": ("base_link",)},
        },
    )
    layers = processor.process(_frame(body)).metadata["visualization"]
    assert np.array(layers["normalized_body"]["body_pos_w"]) == pytest.approx(_positions(body))
    assert _leg(np.array(layers["scaled_body"]["body_pos_w"])) == pytest.approx(0.794)


def _deploy_config(tmp_path, skeleton, height=1.70):
    """The shipped deploy YAML with the two lines an operator changes."""

    text = DEPLOY.read_text(encoding="utf-8")
    assert text.count("skeleton: none ") == text.count("actual_human_height: 1.75 ") == 1
    text = text.replace("skeleton: none ", f"skeleton: {json.dumps(skeleton)} ")
    path = tmp_path / "deploy.yaml"
    path.write_text(text.replace("actual_human_height: 1.75 ", f"actual_human_height: {height} "), encoding="utf-8")
    return load_config(path)


def test_deploy_config_is_off_by_default():
    assert build_processors(load_config(DEPLOY))[0]._skeleton is None


@pytest.mark.parametrize("skeleton", [
    "uniform_scale", "standard_bones", {"method": "standard_bones", "leg_length_m": 0.8},
])
def test_deploy_config_can_select_every_method(tmp_path, skeleton):
    built = build_processors(_deploy_config(tmp_path, skeleton))[0]._skeleton
    expected = skeleton if isinstance(skeleton, str) else skeleton["method"]
    assert built.name == expected


@pytest.mark.parametrize("skeleton, message", [
    ("smpl", "method must be one of"),
    ({"method": "standard_bones", "template": "/missing.json"}, "missing.json"),
])
def test_config_rejects_bad_skeleton_options(tmp_path, skeleton, message):
    with pytest.raises(TeleopValidationError, match=message):
        _deploy_config(tmp_path, skeleton)


@pytest.mark.parametrize("height", [1.75, 1.87])
def test_skeleton_rejects_the_operators_own_height(tmp_path, height):
    assert _deploy_config(tmp_path, "none", height)
    with pytest.raises(TeleopValidationError, match="set actual_human_height to 1.70"):
        _deploy_config(tmp_path, "uniform_scale", height)


def test_pn_link_input_rejects_a_skeleton_method():
    config = load_config(ROOT / "configs/teleop_modular_pnlink_body_hands.yaml")
    name = next(n for n in config.processors if n.startswith("rp1"))
    options = {**config.processor_options, name: {**config.processor_options[name], "skeleton": "uniform_scale"}}
    with pytest.raises(TeleopValidationError, match="input.source: pico"):
        replace(config, processor_options=options)


def test_schema_lists_every_method():
    text = json.dumps(build_config_json_schema())
    assert json.dumps(["none", *SKELETON_METHODS]) in text
