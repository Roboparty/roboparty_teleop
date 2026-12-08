from types import SimpleNamespace

import numpy as np
import pytest

from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.processors import RP1BodyProcessor, SomaBodyRetargeter
from roboparty_teleop.processors.rp1_fk import RP1_24DOF_JOINT_NAMES
from roboparty_teleop.runtime.hhtools_client import hhtools_worker_env, parse_worker_line
from roboparty_teleop.runtime.hhtools_worker import (
    _attach_live_persistent_ik,
    _canonical_arrays,
    _clear_live_persistent_ik,
    _live_post_ik_foot_overrides,
    _parse_rest_pose,
    _remap_qpos,
    _scaled_pico,
    _seed_model_joint_q,
    _split_ik_objectives,
    _stack_live_source_frames,
    _step_persistent_ik,
)
from tests.test_pipeline import full_frame
from tests.test_rp1_body_alignment import DIRECT_GMR_NAMES, teleop_frame


class FakeHHToolsClient:
    def __init__(self) -> None:
        self.reset_count = 0
        self.closed = False
        self.last_poses = None

    def retarget(self, aligned_poses):
        self.last_poses = aligned_poses
        qpos = np.asarray([0.1, 0.2, 0.3, 1.0, 0.0, 0.0, 0.0] + list(range(24)), dtype=np.float64)
        scaled = {
            name: [np.asarray(aligned_poses[name][0], dtype=np.float64), np.asarray(aligned_poses[name][1])]
            for name in DIRECT_GMR_NAMES
        }
        return qpos, scaled

    def on_tracking_lost(self) -> None:
        self.reset_count += 1

    def close(self) -> None:
        self.closed = True


def test_hhtools_worker_env_drops_teleop_pythonpath(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/tmp/gmr/lib/python3.10/site-packages:/tmp/teleop")
    monkeypatch.setenv("TELEOP_PYTHON_SITE", "/tmp/gmr/lib/python3.10/site-packages")
    monkeypatch.setenv("PYTHONHOME", "/tmp/gmr")
    monkeypatch.setenv("HHTOOLS_PYTHON", "/tmp/hhtools/bin/python")
    env = hhtools_worker_env()
    assert "PYTHONPATH" not in env
    assert "PYTHONHOME" not in env
    assert "TELEOP_PYTHON_SITE" not in env
    assert env["HHTOOLS_PYTHON"] == "/tmp/hhtools/bin/python"


def test_seed_model_joint_q_overwrites_rest_pose():
    storage = np.zeros(10, dtype=np.float32)
    pipeline = SimpleNamespace(ctx=SimpleNamespace(model=SimpleNamespace(joint_q=storage)))
    assert _seed_model_joint_q(pipeline, np.arange(10, dtype=np.float32))
    np.testing.assert_allclose(storage, np.arange(10, dtype=np.float32))
    assert _seed_model_joint_q(pipeline, []) is False


def test_live_post_ik_foot_overrides_default_off():
    assert _live_post_ik_foot_overrides(SimpleNamespace()) == {
        "clip_floor_snap": False,
        "foot_clamp_anti_float": False,
        "foot_clamp_anti_penetration": False,
        "post_ik_foot_clamps": False,
    }


def test_live_post_ik_foot_overrides_follow_cli():
    args = SimpleNamespace(
        clip_floor_snap=False,
        foot_clamp_anti_float=True,
        foot_clamp_anti_penetration=True,
    )
    assert _live_post_ik_foot_overrides(args) == {
        "clip_floor_snap": False,
        "foot_clamp_anti_float": True,
        "foot_clamp_anti_penetration": True,
        "post_ik_foot_clamps": True,
    }


def test_stack_live_source_frames_warmup_on_reset():
    current_pos = np.ones((4, 3), dtype=np.float32)
    current_quat = np.zeros((4, 4), dtype=np.float32)
    current_quat[:, 3] = 1.0
    stacked_pos, stacked_quat = _stack_live_source_frames(
        current_pos,
        current_quat,
        (np.zeros((4, 3), dtype=np.float32), np.zeros((4, 4), dtype=np.float32)),
        reset=True,
        warmup_frames=8,
        persist_ik_solver=True,
    )
    assert stacked_pos.shape == (8, 4, 3)
    np.testing.assert_allclose(stacked_pos[0], current_pos)
    np.testing.assert_allclose(stacked_quat[-1], current_quat)


def test_stack_live_source_frames_persist_uses_current_only():
    current_pos = np.full((4, 3), 2.0, dtype=np.float32)
    current_quat = np.zeros((4, 4), dtype=np.float32)
    current_quat[:, 3] = 1.0
    previous = (np.zeros((4, 3), dtype=np.float32), np.zeros((4, 4), dtype=np.float32))
    stacked_pos, stacked_quat = _stack_live_source_frames(
        current_pos,
        current_quat,
        previous,
        reset=False,
        warmup_frames=8,
        persist_ik_solver=True,
    )
    assert stacked_pos.shape == (1, 4, 3)
    np.testing.assert_allclose(stacked_pos[0], current_pos)
    np.testing.assert_allclose(stacked_quat[0], current_quat)


def test_stack_live_source_frames_without_persist_keeps_prev_and_current():
    current_pos = np.full((4, 3), 2.0, dtype=np.float32)
    current_quat = np.zeros((4, 4), dtype=np.float32)
    current_quat[:, 3] = 1.0
    prev_pos = np.zeros((4, 3), dtype=np.float32)
    prev_quat = np.zeros((4, 4), dtype=np.float32)
    stacked_pos, _ = _stack_live_source_frames(
        current_pos,
        current_quat,
        (prev_pos, prev_quat),
        reset=False,
        warmup_frames=8,
        persist_ik_solver=False,
    )
    assert stacked_pos.shape == (2, 4, 3)
    np.testing.assert_allclose(stacked_pos[0], prev_pos)
    np.testing.assert_allclose(stacked_pos[1], current_pos)


def test_split_ik_objectives_and_clear_persist():
    pos = SimpleNamespace(set_target_position=lambda *args: None)
    rot = SimpleNamespace(set_target_rotation=lambda *args: None)
    other = SimpleNamespace()
    positions, rotations = _split_ik_objectives(SimpleNamespace(objectives=[pos, rot, other]))
    assert positions == [pos]
    assert rotations == [rot]
    pipeline = SimpleNamespace(_live_persistent_ik={"solver": object(), "joint_q": 1})
    _clear_live_persistent_ik(pipeline)
    assert pipeline._live_persistent_ik["solver"] is None
    assert pipeline._live_persistent_ik["joint_q"] is None


def test_step_persistent_ik_does_not_call_reset():
    class _JointQ:
        def __init__(self) -> None:
            self.data = np.arange(8, dtype=np.float32).reshape(1, 8)

        def numpy(self):
            return self.data

    class _Solver:
        def __init__(self) -> None:
            self.steps = 0
            self.resets = 0

        def reset(self) -> None:
            self.resets += 1

        def step(self, joint_q, _out, iterations=24) -> None:
            self.steps += 1
            joint_q.data = joint_q.data + 1.0

    pos = SimpleNamespace(last=None)
    pos.set_target_position = lambda _idx, value: setattr(pos, "last", value)
    rot = SimpleNamespace(last=None)
    rot.set_target_rotation = lambda _idx, value: setattr(rot, "last", value)
    solver = _Solver()
    joint_q = _JointQ()
    targets = np.zeros((2, 1, 7), dtype=np.float32)
    targets[1, 0, 2] = 0.4
    out = _step_persistent_ik(
        {
            "solver": solver,
            "joint_q": joint_q,
            "positions": [pos],
            "rotations": [rot],
            "vec3": lambda *values: values,
            "quat": lambda *values: values,
        },
        targets,
        ik_iterations=3,
    )
    assert solver.resets == 0
    assert solver.steps == 2
    assert out.shape == (2, 8)
    assert pos.last[2] == pytest.approx(0.4)


def test_attach_live_persistent_ik_reuses_without_original():
    calls = {"n": 0}

    def original(ik_targets, **_kwargs):
        calls["n"] += 1
        return np.zeros((ik_targets.shape[0], 8), dtype=np.float32)

    pipeline = SimpleNamespace(
        config=SimpleNamespace(ik_iterations=3),
        _solve_ik_sequence_inner=original,
    )
    _attach_live_persistent_ik(pipeline)

    class _JointQ:
        def numpy(self):
            return np.zeros((1, 8), dtype=np.float32)

    class _Solver:
        def step(self, *_args, **_kwargs) -> None:
            return None

    pos = SimpleNamespace(set_target_position=lambda *_args: None)
    rot = SimpleNamespace(set_target_rotation=lambda *_args: None)
    pipeline._live_persistent_ik.update(
        {
            "solver": _Solver(),
            "joint_q": _JointQ(),
            "positions": [pos],
            "rotations": [rot],
            "vec3": lambda *values: values,
            "quat": lambda *values: values,
        }
    )
    targets = np.zeros((1, 1, 7), dtype=np.float32)
    out = pipeline._solve_ik_sequence_inner(targets)
    assert calls["n"] == 0
    assert np.asarray(out).shape == (1, 8)


def test_live_rest_pose_defaults_to_bind():
    assert _parse_rest_pose("bind") == "bind"
    assert _parse_rest_pose("frame0") == "frame0"
    assert _parse_rest_pose("") == "bind"
    with pytest.raises(ValueError, match="rest_pose"):
        _parse_rest_pose("tpose")


def test_parse_worker_line_skips_warp_banners():
    assert parse_worker_line("") is None
    assert parse_worker_line("Warp CUDA error 304: OS call failed\n") is None
    assert parse_worker_line("   Devices:\n") is None
    ready = parse_worker_line('{"type":"ready","dof_names":["left_knee_joint"]}\n')
    assert ready == {"type": "ready", "dof_names": ["left_knee_joint"]}


def test_worker_remaps_dofs_by_name_and_root_to_wxyz():
    reversed_names = tuple(reversed(RP1_24DOF_JOINT_NAMES))
    joint_values = np.arange(len(reversed_names), dtype=np.float64)
    # HHTools root is xyz + xyzw.
    row = np.concatenate(([4.0, 5.0, 6.0, 0.0, 0.0, 0.0, 1.0], joint_values))
    qpos = np.asarray(_remap_qpos(row, reversed_names), dtype=np.float64)
    assert qpos.shape == (31,)
    np.testing.assert_allclose(qpos[:3], [4.0, 5.0, 6.0])
    np.testing.assert_allclose(qpos[3:7], [1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(qpos[7:], np.arange(len(RP1_24DOF_JOINT_NAMES))[::-1])


def test_worker_canonical_arrays_follow_pico_order():
    positions = np.arange(24 * 3, dtype=np.float64).reshape(24, 3)
    quaternions = np.tile(np.asarray([0.0, 1.0, 0.0, 0.0]), (24, 1))
    canonical_pos, canonical_quat = _canonical_arrays(positions, quaternions)
    pelvis = BODY_JOINT_NAMES.index("Pelvis")
    np.testing.assert_allclose(canonical_pos[0], positions[pelvis])
    np.testing.assert_allclose(canonical_quat[0], [1.0, 0.0, 0.0, 0.0])


def test_worker_scaled_output_is_empty_without_scaler_preview():
    names, positions, quaternions = _scaled_pico(None)
    assert names == []
    assert positions == []
    assert quaternions == []


def test_soma_backend_with_injected_client_keeps_31_wxyz_contract():
    client = FakeHHToolsClient()
    backend = SomaBodyRetargeter(client=client)
    frame = XRobotFrameNormalizer().normalize(full_frame())
    result = RP1BodyProcessor(backend, name="rp1_gmr").process(frame)
    assert result.processor == "rp1_gmr"
    assert list(result.root_position) == [0.1, 0.2, 0.3]
    assert list(result.root_orientation) == [1.0, 0.0, 0.0, 0.0]
    assert list(result.joint_position) == list(range(24))
    RP1BodyProcessor(backend).on_tracking_lost()
    backend.close()
    assert client.reset_count == 1
    assert client.closed is True


def test_soma_visualization_preserves_sparse_scaled_body():
    client = FakeHHToolsClient()

    def reference_builder(qpos, _frame):
        return {
            "body_position": np.zeros((27, 3)),
            "body_orientation": np.tile([1.0, 0.0, 0.0, 0.0], (27, 1)),
            "metadata": {"body_names": tuple(f"body_{index}" for index in range(27))},
        }

    result = RP1BodyProcessor(
        SomaBodyRetargeter(client=client),
        name="rp1_soma",
        reference_builder=reference_builder,
        capture_visualization=True,
        height_strategy="none",
    ).process(teleop_frame())
    scaled = result.metadata["visualization"]["scaled_body"]
    assert result.processor == "rp1_soma"
    expected_names = tuple(name for name in BODY_JOINT_NAMES if name in DIRECT_GMR_NAMES)
    assert scaled["body_names"] == expected_names
    assert scaled["direct_ik_mask"] == (True,) * 14
    assert scaled["direct_gmr_mask"] == scaled["direct_ik_mask"]
    assert scaled["completion_method"] == ("direct_ik",) * 14
    assert len(scaled["body_pos_w"]) == 14
