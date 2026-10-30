"""Shared profile, nonlinear FK/Jacobian, filtering, and six-channel contracts."""

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from rp_teleop.config import PreviewConfig
from rp_teleop.hand_model import HandModelProfile
from rp_teleop.live_config import LiveConfig
from rp_teleop.visualization.model import RobotModel, load_urdf


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "configs/hands/rphand.yaml"


@pytest.fixture
def profile():
    return HandModelProfile.load(PROFILE)


@pytest.fixture(params=("left", "right"))
def solver(request):
    pytest.importorskip("pinocchio")
    pytest.importorskip("nlopt")
    from rp_teleop.processors.hands.dexpilot import RPHandRetargeter
    return RPHandRetargeter(request.param, ROOT / "configs/hands/pn_hand_dexpilot.yaml")


def test_profile_exact_knots_interpolation_and_boundary_slopes(profile):
    np.testing.assert_allclose(np.degrees(profile.active_limits[:, 1]), [87.5, 65, 72, 72, 72, 72])
    for curve in profile.couplings:
        for i, (x, y) in enumerate(zip(curve.x, curve.y)):
            value, slope = curve.evaluate(x)
            assert value == pytest.approx(y, abs=1e-14)
            assert slope == curve.slopes[min(i, len(curve.slopes) - 1)]
        for x in (curve.x[:-1] + curve.x[1:]) / 2:
            assert curve.evaluate(x)[0] == pytest.approx(np.interp(x, curve.x, curve.y), abs=1e-14)
        assert curve.evaluate(curve.x[0] - 0.1) == (curve.y[0], 0.0)
        assert curve.evaluate(curve.x[-1] + 0.1) == (curve.y[-1], 0.0)


def test_solver_preview_and_mapping_agree_on_both_hands(solver, profile):
    config = PreviewConfig.load(ROOT / "configs/teleop/preview.yaml")
    preview = RobotModel(config, load_meshes=False)
    core, side = solver._retargeting, solver.side
    robot, adaptor = core.optimizer.robot, core.optimizer.adaptor
    np.testing.assert_allclose(core.joint_limits, profile.active_limits)
    np.testing.assert_allclose(core.optimizer.opt.get_upper_bounds(), profile.active_limits[:, 1])
    for ratio in (0, 0.25, 0.5, 0.75, 1):
        counts = [round(10000 * ratio)] * 6
        configuration = preview.hand_angles(side, counts)
        active = np.array([configuration[n] for n in profile.joint_names])
        assert solver.mapping.to_counts(active) == tuple(counts)
        q = np.zeros(robot.dof)
        q[adaptor.idx_pin2target] = active
        q = adaptor.forward_qpos(q)
        np.testing.assert_allclose(q, [configuration[n] for n in robot.dof_joint_names], atol=1e-12)
        robot.compute_forward_kinematics(q)
        preview.hands[side].update_cfg(configuration)
        for i in range(1, 6):
            name = f"finger{i}_tip"
            np.testing.assert_allclose(robot.get_link_pose(robot.get_link_index(name)),
                                       preview.hands[side].get_transform(name), atol=1e-10)
    np.testing.assert_allclose(np.degrees([configuration[c.follower] for c in profile.couplings]),
                               [56.989175, 99.523687, 101.541977, 101.535285, 92.305244], atol=1e-6)
    # The source URDF is still the original linear baseline.
    original = load_urdf(config.hand_urdfs[side], load_meshes=False)
    assert original.joint_map["finger12"].limit.upper == 1.4
    assert original.joint_map["finger22"].mimic is not None


def test_output_preserves_solved_thumb_flexion_independently_of_side_swing(solver, profile, monkeypatch):
    core = solver._retargeting
    # A nearly full side swing must not impose extra flexion after retargeting.
    active = profile.active_limits[:, 1] * [0.95, 0.1, 0.3, 0.4, 0.5, 0.6]
    cfg = profile.configuration(dict(zip(profile.joint_names, active)))
    solved = np.array([cfg[name] for name in core.joint_names])
    monkeypatch.setattr(core, "retarget", lambda _: solved.copy())
    monkeypatch.setattr(core.optimizer, "opt", SimpleNamespace(last_optimize_result=lambda: 3))
    actual = solver.solve(np.zeros((6, 3)))
    np.testing.assert_allclose(actual, active)
    assert solver.mapping.to_counts(actual) == (9500, 1000, 3000, 4000, 5000, 6000)


def test_nonlinear_fingertip_jacobian_matches_finite_difference(solver):
    optimizer = solver._retargeting.optimizer
    robot, adaptor = optimizer.robot, optimizer.adaptor
    q = np.zeros(robot.dof)
    q[adaptor.idx_pin2target] = [0.713, 0.537, 0.623, 0.711, 0.819, 0.914]
    q = adaptor.forward_qpos(q)
    for i in range(1, 6):
        link = robot.get_link_index(f"finger{i}_tip")
        adaptor.forward_qpos(q)
        robot.compute_forward_kinematics(q)
        rotation = robot.get_link_pose(link)[:3, :3].copy()
        jacobian = rotation @ robot.compute_single_link_local_jacobian(q, link)[:3]
        actual = adaptor.backward_jacobian(jacobian)
        numerical = np.empty((3, 6))
        for j, index in enumerate(adaptor.idx_pin2target):
            positions = []
            for sign in (1, -1):
                changed = q.copy()
                changed[index] += sign * 1e-6
                robot.compute_forward_kinematics(adaptor.forward_qpos(changed))
                positions.append(robot.get_link_pose(link)[:3, 3].copy())
            numerical[:, j] = (positions[0] - positions[1]) / 2e-6
        np.testing.assert_allclose(actual, numerical, atol=1e-8, rtol=1e-5)


def test_filter_expands_passives_after_smoothing_and_reset(solver, profile, monkeypatch):
    core = solver._retargeting
    sequence = iter([np.zeros(6), profile.active_limits[:, 1].copy()])
    monkeypatch.setattr(core.optimizer, "retarget", lambda **_: next(sequence))
    core.retarget(np.zeros((15, 3)))
    q = core.retarget(np.zeros((15, 3)))
    active = q[core.optimizer.idx_pin2target]
    np.testing.assert_allclose(active, profile.active_limits[:, 1] * 0.35)
    assert core.filter.y.shape == (6,)
    expected = profile.configuration(dict(zip(profile.joint_names, active)))
    np.testing.assert_allclose(q, [expected[n] for n in core.joint_names], atol=1e-12)
    solver.reset()
    assert not core.filter.is_init
    state = core.get_qpos()
    expected = profile.configuration(dict(zip(profile.joint_names, core.last_qpos)))
    np.testing.assert_allclose(state, [expected[n] for n in core.joint_names], atol=1e-12)


def test_solve_does_not_read_configuration_per_frame(solver, profile, monkeypatch):
    robot = solver._retargeting.optimizer.robot
    q = solver._retargeting.get_qpos()
    robot.compute_forward_kinematics(q)
    points = np.vstack([np.zeros(3)] + [robot.get_link_pose(robot.get_link_index(f"finger{i}_tip"))[:3, 3]
                                      for i in range(1, 6)])
    def unexpected_read(*args, **kwargs):
        raise AssertionError("Configuration must be loaded before solving")
    monkeypatch.setattr(Path, "open", unexpected_read)
    for _ in range(3):
        angles = solver.solve(points)
        assert np.all(angles >= profile.active_limits[:, 0])
        assert np.all(angles <= profile.active_limits[:, 1])
        assert len(solver.mapping.to_counts(angles)) == 6


@pytest.mark.parametrize("problem", ["range", "domain", "nan", "duplicate_x", "reversed_y", "driver"])
def test_invalid_profile_is_rejected_at_startup(tmp_path, problem):
    doc = yaml.safe_load(PROFILE.read_text())
    table = json.loads((PROFILE.parent / doc["kinematics"]["coupling_table"]).read_text())
    entry = table["tables"]["finger22"]
    if problem == "range":
        doc["kinematics"]["active_limits_degrees"]["finger21"] = [72, 0]
    elif problem == "domain":
        doc["kinematics"]["active_limits_degrees"]["finger21"] = [0, 120]
    elif problem == "nan":
        entry["samples_degrees"][1][1] = float("nan")
    elif problem == "duplicate_x":
        entry["samples_degrees"][1][0] = 0
    elif problem == "reversed_y":
        entry["samples_degrees"][1][1] = -1
    else:
        entry["driver"] = "finger12"
    (tmp_path / "table.json").write_text(json.dumps(table))
    doc["kinematics"]["coupling_table"] = "table.json"
    path = tmp_path / "rphand.yaml"
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError):
        HandModelProfile.load(path)


def test_pn_pico_and_preview_share_profile_and_reject_mismatch(monkeypatch):
    for name in ("pnlink", "pn_demo", "pico_skeleton"):
        config = LiveConfig.load(ROOT / f"configs/teleop/{name}.yaml")
        assert config.preview.hand_model_profile == PROFILE
    original = PreviewConfig.load
    monkeypatch.setattr(PreviewConfig, "load", lambda path: replace(original(path), hand_model_profile=None))
    with pytest.raises(ValueError, match="same hand_model_profile"):
        LiveConfig.load(ROOT / "configs/teleop/pnlink.yaml")


@pytest.mark.parametrize("config_name", ("pn_hand_dexpilot", "rp_hand_dexpilot"))
@pytest.mark.parametrize("side", ("left", "right"))
def test_current_profile_continuous_gestures_and_reset(config_name, side):
    pytest.importorskip("pinocchio")
    pytest.importorskip("nlopt")
    from rp_teleop.processors.hands import RPHandRetargeter
    solver = RPHandRetargeter(side, ROOT / f"configs/hands/{config_name}.yaml")
    cases = json.loads((ROOT / "tests/fixtures/pn_legacy_reference.json").read_text())["hands"][side]
    preview = RobotModel(PreviewConfig.load(ROOT / "configs/teleop/preview.yaml"), load_meshes=False)
    observed, first = [], None
    for case in cases:
        for _ in range(12):
            angles = solver.solve(case["points"])
            counts = solver.mapping.to_counts(angles)
            if first is None:
                first = angles.copy()
            assert np.isfinite(angles).all()
            assert np.all(angles >= solver.joint_limits[:, 0])
            assert np.all(angles <= solver.joint_limits[:, 1])
            shown = preview.hand_angles(side, counts)
            np.testing.assert_allclose([shown[n] for n in solver.hand_profile.joint_names], angles, atol=1e-4)
        observed.append(counts)
    assert np.all(np.ptp(observed, axis=0) > 1000)
    solver.reset()
    np.testing.assert_allclose(solver.solve(cases[0]["points"]), first, atol=2e-5, rtol=0)
