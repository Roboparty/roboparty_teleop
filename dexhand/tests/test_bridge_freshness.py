from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("rclpy")
from dexhand import bridge


@pytest.mark.parametrize("solve_ns,expected_active", [(10, True), (300, False)])
def test_solve_duration_counts_towards_input_timeout(monkeypatch, solve_ns, expected_active):
    times = iter((1000, 1000 + solve_ns))
    monkeypatch.setattr(bridge.time, "monotonic_ns", lambda: next(times))
    monkeypatch.setattr(bridge, "canonical_hand_state", lambda msg: np.zeros((26, 7)))
    node = SimpleNamespace(
        skeleton_source_stamp_ns=None, skeleton_update_ns=0, skeleton_target=None,
        input_timeout_ns=250, hand_tracking_active=False,
        retargeter=SimpleNamespace(retarget_counts=lambda state: np.zeros(6)),
        _valid_frame=lambda *args: True,
    )
    node._clear_skeleton = lambda: bridge.DexHandTeleopBridge._clear_skeleton(node)
    message = SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=1, nanosec=0)))
    bridge.DexHandTeleopBridge._on_hand_poses(node, message)
    assert node.hand_tracking_active is expected_active
    assert node.skeleton_update_ns == (1000 if expected_active else 0)
    assert (node.skeleton_target is not None) is expected_active
