"""Contract and adapter checks for the PICO skeleton hand path."""

from pathlib import Path
import queue
import multiprocessing as mp
from types import SimpleNamespace

import numpy as np
import pytest

from rp_teleop.contracts.frames import CHANNELS, HAND_POINTS_SIZE, SourceFrame
from rp_teleop.live_config import LiveConfig
from rp_teleop.runtime.buffers import Latest, StopSignal
from rp_teleop.sources.pico import PicoAdapter, poll_snapshot
from rp_teleop.sources.pico_hand import canonical_hand_to_points
from rp_teleop.processors.hands.mapping import HandCountMapping


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/teleop/pico.yaml"


def _hand_rows(offset=0.0):
    rows = []
    for index in range(26):
        rows.append([offset + index * 0.001, 0.0, 0.02 + index * 0.001, 0.0, 0.0, 0.0, 1.0])
    return rows


def test_source_frame_accepts_only_controller_or_six_point_hand_payloads():
    values = tuple(canonical_hand_to_points(_hand_rows(), "left").flat)
    frame = SourceFrame("left", 1, 0, 10, 10, values)
    assert len(frame.values) == HAND_POINTS_SIZE
    with pytest.raises(ValueError):
        SourceFrame("left", 1, 0, 10, 10, (0.0,))
    with pytest.raises(ValueError):
        SourceFrame("left", 1, 0, 10, 10, (0.0,) * 182)
    invalid = SourceFrame("left", 2, 1, 11, 11, (1.0,), valid=False, reason="inactive")
    assert invalid.values == ()


def test_skeleton_snapshot_is_split_without_controller_getters():
    config = LiveConfig.load(CONFIG)
    config = config.__class__(**{**config.__dict__, "hand_mode": "skeleton"})
    boxes = {channel: Latest() for channel in CHANNELS}
    adapter = PicoAdapter(boxes, queue.Queue(), StopSignal(mp.get_context("spawn")), config)
    adapter.handle(
        {
            "body": {"available": False},
            "controllers": {},
            "hands": {
                "left": {"is_active": True, "tracking_state": _hand_rows(), "timestamp_ns": 10},
                "right": {"is_active": False, "timestamp_ns": 10},
            },
        },
        now=100,
    )
    left = boxes["left"].get()
    right = boxes["right"].get()
    assert left.valid and len(left.values) == HAND_POINTS_SIZE
    raw = np.asarray(_hand_rows())
    # SDK wrist is index 1, not palm index 0. Global basis changes cancel
    # when both wrist orientation and fingertip positions are transformed.
    expected = (raw[[1, 5, 10, 15, 20, 25], :3] - raw[1, :3]) * [1, -1, -1]
    np.testing.assert_allclose(np.asarray(left.values).reshape(6, 3), expected, atol=1e-7)
    assert not right.valid and "inactive" in right.reason


def test_poll_snapshot_can_skip_optional_hand_api():
    class ControllerOnlySDK:
        def is_body_data_available(self):
            return False

        def get_left_controller_pose(self):
            return (0, 0, 0, 0, 0, 0, 1)

        def get_right_controller_pose(self):
            return (0, 0, 0, 0, 0, 0, 1)

        def get_left_trigger(self): return 0.0
        def get_right_trigger(self): return 0.0
        def get_left_grip(self): return 0.0
        def get_right_grip(self): return 0.0
        def get_X_button(self): return False
        def get_A_button(self): return False
        def get_Y_button(self): return False
        def get_B_button(self): return False
        def get_left_axis_click(self): return False
        def get_right_axis_click(self): return False

    snapshot = poll_snapshot(ControllerOnlySDK(), include_hands=False)
    assert "hands" not in snapshot
    assert set(snapshot["controllers"]) == {"left", "right"}


def test_dexpilot_solver_returns_six_bounded_counts():
    pytest.importorskip("pinocchio")
    pytest.importorskip("nlopt")
    from rp_teleop.processors.hands import RPHandRetargeter

    state = np.asarray(_hand_rows(), dtype=np.float32)
    for side in ("left", "right"):
        solver = RPHandRetargeter(side, ROOT / "configs/hands/rp_hand_dexpilot.yaml")
        angles = solver.solve(canonical_hand_to_points(state, side))
        counts = solver.mapping.to_counts(angles)
        assert len(counts) == 6
        assert all(0 <= value <= 10000 for value in counts)


@pytest.mark.parametrize("side,signs", [("left", (1, -1, -1)), ("right", (-1, 1, -1))])
def test_pico_points_order_axes_and_world_pose_invariance(side, signs):
    state = np.asarray(_hand_rows(), dtype=float)
    tips = [0, 5, 10, 15, 20, 25]
    expected = (state[tips, :3] - state[0, :3]) * signs
    np.testing.assert_allclose(canonical_hand_to_points(state, side), expected, atol=1e-7)
    # Rotate the complete hand 90 degrees around world Z and translate it.
    rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    state[:, :3] = state[:, :3] @ rotation.T + [1, 2, 3]
    state[:, 3:] = [0, 0, np.sqrt(0.5), np.sqrt(0.5)]
    np.testing.assert_allclose(canonical_hand_to_points(state, side), expected, atol=3e-7)
    state[0, 3:] = 0
    with pytest.raises(ValueError, match="quaternion"):
        canonical_hand_to_points(state, side)


def test_motor_mapping_reverse_clamp_and_validation():
    limits = np.tile([-1.0, 1.0], (6, 1))
    mapping = HandCountMapping(limits, counts_min=[100] * 6, counts_max=[9000] * 6,
                               reverse=[False, True, False, True, False, False])
    assert mapping.to_counts([-2, -1, 0, 0, 1, 2]) == (100, 9000, 5000, 5000, 9000, 9000)
    with pytest.raises(ValueError):
        mapping.to_counts([float("nan")] * 6)
    with pytest.raises(ValueError):
        HandCountMapping(limits, reverse=[0] * 6)
    with pytest.raises(ValueError):
        HandCountMapping(limits, counts_max=[10001] * 6)


def test_solver_reset_clears_filter_and_projection_and_rejects_failed_solution(monkeypatch):
    pytest.importorskip("pinocchio")
    pytest.importorskip("nlopt")
    from rp_teleop.processors.hands import RPHandRetargeter

    solver = RPHandRetargeter("left", ROOT / "configs/hands/rp_hand_dexpilot.yaml")
    points = canonical_hand_to_points(_hand_rows(), "left")
    solver.solve(points)
    core = solver._retargeting
    core.optimizer.projected[:] = True
    solver.reset()
    assert not core.optimizer.projected.any()
    assert not core.filter.is_init
    assert core.num_retargeting == 0
    np.testing.assert_allclose(core.last_qpos, core.joint_limits.mean(axis=1))
    with pytest.raises(ValueError, match="wrist-local"):
        solver.solve(points + 1)
    monkeypatch.setattr(core.optimizer.opt, "last_optimize_result", lambda: -1)
    with pytest.raises(ValueError, match="valid solution"):
        solver.solve(points)
    assert not core.filter.is_init


def test_hand_worker_resets_generations_and_rejects_expired_results(monkeypatch):
    from rp_teleop.runtime import workers
    import rp_teleop.processors.hands as hands

    clock = [1000]
    resets, solves, results = [], [], []
    stopped = [False]
    stop = SimpleNamespace(is_set=lambda: stopped[0], wait=lambda _: None)
    values = tuple(canonical_hand_to_points(_hand_rows(), "left").flat)
    frames = iter([
        SourceFrame("left", 1, 1, 1000, 0, values),
        SourceFrame("left", 2, 2, 1000, 0, values),
        SourceFrame("left", 3, 3, 1000, 0, (), False, "inactive"),
        SourceFrame("left", 4, 4, 100, 0, values),
        SourceFrame("left", 5, 4, 1000, 0, values),
    ])

    def get():
        frame = next(frames, None)
        if frame is None:
            stopped[0] = True
        return frame

    def solve(points):
        solves.append(points)
        if len(solves) == 3:
            clock[0] += 101
        return np.zeros(6)

    processor = SimpleNamespace(reset=lambda: resets.append(len(results)), solve=solve,
                                mapping=SimpleNamespace(to_counts=lambda _: (0,) * 6))
    monkeypatch.setitem(hands.__dict__, "RPHandRetargeter", lambda *_: processor)
    monkeypatch.setattr(workers.time, "monotonic_ns", lambda: clock[0])
    config = SimpleNamespace(controller={"left": {}}, pn={}, hand_mode="skeleton",
                             performance_log=False, performance_log_dir="logs/performance",
                             hand_dexpilot_config=None, timeout_ns={"left": 100}, worker_poll_s=0)
    status = queue.Queue()
    workers.hand_worker(config, "left", SimpleNamespace(get=get),
                        SimpleNamespace(put=lambda value: None),
                        SimpleNamespace(put=results.append), stop, status)
    assert status.get()[0] == "ready" and status.empty()
    assert len(solves) == 3
    assert all(np.asarray(points).shape == (6, 3) for points in solves)
    assert [result.target is not None for result in results] == [True, True, False, False, False]
    assert results[2].error == "inactive"
    assert "expired" in results[3].error
    assert "during solve" in results[4].error
    assert {0, 1, 2, 3, 4}.issubset(resets)
