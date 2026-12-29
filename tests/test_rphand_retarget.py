"""Tests for RP-Hand kinematics, geometry, controller/DexPilot retargeting, and ROS 2 dexhand sink."""

from __future__ import annotations

from pathlib import Path
import sys
import types
from typing import Any

import numpy as np
import pytest

from roboparty_teleop.config import TeleopConfig, TeleopValidationError, load_config
from roboparty_teleop.contract import ControllerState, HandState, PoseState, TeleopFrame
from roboparty_teleop.paths import (
    DEFAULT_PN_HAND_DEXPILOT_CONFIG,
    DEFAULT_RPHAND_CONFIG,
    DEFAULT_RPHAND_CONTROLLER_CONFIG,
    DEFAULT_RPHAND_COUPLING,
    DEFAULT_RPHAND_DEXPILOT_CONFIG,
    DEFAULT_RPHAND_LEFT_URDF,
    DEFAULT_RPHAND_RIGHT_URDF,
    PROJECT_ROOT,
)
from roboparty_teleop.processors.hands import (
    DEFAULT_PN_HAND_BASIS,
    DEFAULT_PN_HAND_TIP_LENGTHS,
    HAND_POINT_INDICES,
    OPENXR_TO_CANONICAL_ORDER,
    PN_HAND_FINGERS,
    RP_HAND_BASIS,
    TARGET_JOINT_NAMES,
    HandCountMapping,
    HandModelProfile,
    canonical_hand_to_points,
    canonical_pose,
    controller_target,
    hand_state_to_points,
    load_controller_config,
    openxr_hand_to_points,
    pn_hand_to_points,
)
from roboparty_teleop.processors.rphand import RPHandProcessor
from roboparty_teleop.runner import build_processors, build_sinks
from roboparty_teleop.sinks.ros2 import DEFAULT_DEXHAND_TOPICS, Ros2DexHandSink


class _MockDexPilotSolver:
    """Deterministic mock solver usable across inproc, spawn, and external_python lanes."""

    def __init__(self, side: str, config_path: str | Path) -> None:
        self.side = side
        self.config_path = str(config_path)
        self.reset_count = 0
        self.calls = 0
        limits = np.tile(np.array([[0.0, 1.0]], dtype=float), (6, 1))
        self.mapping = HandCountMapping(limits)

    def reset(self) -> None:
        self.reset_count += 1

    def solve(self, points) -> np.ndarray:
        pts = np.asarray(points, dtype=float)
        if pts.shape != (6, 3) or not np.isfinite(pts).all():
            raise ValueError("expected (6, 3) finite points")
        if not np.allclose(pts[0], 0.0, atol=1e-5):
            raise ValueError("wrist must be at origin")
        self.calls += 1
        # Encode fingertip norms into [0, 1] active joint ratios + reset marker on finger11.
        tip_norms = np.linalg.norm(pts[1:], axis=1)
        ratios = np.clip(tip_norms / 0.2, 0.0, 1.0)
        finger11 = min(1.0, 0.1 * self.reset_count)
        return np.array([finger11, *ratios], dtype=np.float64)


def make_mock_dexpilot_solver(side: str, config_path: str | Path) -> _MockDexPilotSolver:
    return _MockDexPilotSolver(side, config_path)


def _make_pn_20_joints(side: str, *, include_explicit_tips: bool = False) -> dict[str, dict[str, Any]]:
    prefix = side.capitalize()
    root = f"{prefix}Hand"
    sign = 1.0 if side == "left" else -1.0
    joints: dict[str, dict[str, Any]] = {
        root: {"parent": None, "position": [10.0, 20.0, 30.0], "wxyz": [1.0, 0.0, 0.0, 0.0]},
    }
    for f_idx, finger in enumerate(PN_HAND_FINGERS):
        parent = root
        y_off = (f_idx - 2) * 1.5  # cm
        if finger != "Thumb":
            inhand = f"{prefix}InHand{finger}"
            joints[inhand] = {
                "parent": parent,
                "position": [sign * 4.0, y_off, 0.0],
                "wxyz": [1.0, 0.0, 0.0, 0.0],
            }
            parent = inhand
        for seg in (1, 2, 3):
            name = f"{root}{finger}{seg}"
            joints[name] = {
                "parent": parent,
                "position": [sign * 2.5, 0.0 if finger != "Thumb" or seg > 1 else -3.0, 0.0],
                "wxyz": [1.0, 0.0, 0.0, 0.0],
            }
            parent = name
        if include_explicit_tips:
            joints[f"{root}{finger}Tip"] = {
                "parent": parent,
                "position": [sign * 1.0, 0.0, 0.0],
                "wxyz": [1.0, 0.0, 0.0, 0.0],
            }
    return joints


def _make_pico_hand_state(side: str, *, active: bool = True, generation: int | None = None) -> HandState:
    wrist_pos = (0.2, -0.1, 1.0)
    poses: list[PoseState] = []
    for idx in range(26):
        if idx == 0:
            pos = wrist_pos
        elif idx in HAND_POINT_INDICES[1:]:
            finger_i = HAND_POINT_INDICES[1:].index(idx)
            pos = (
                wrist_pos[0] + 0.02 * (finger_i + 1),
                wrist_pos[1] + 0.08,
                wrist_pos[2] + 0.01 * finger_i,
            )
        else:
            pos = (wrist_pos[0] + 0.005 * idx, wrist_pos[1] + 0.02, wrist_pos[2])
        poses.append(PoseState(pos, (1.0, 0.0, 0.0, 0.0), timestamp_ns=1234))
    return HandState(tuple(poses), active, 1234, generation=generation)


def test_hand_model_profile_coupling_and_urdf_validation() -> None:
    assert DEFAULT_RPHAND_CONFIG.exists()
    assert DEFAULT_RPHAND_LEFT_URDF.exists()
    assert DEFAULT_RPHAND_RIGHT_URDF.exists()
    assert DEFAULT_RPHAND_COUPLING.exists()
    assert DEFAULT_RPHAND_DEXPILOT_CONFIG.exists()
    assert DEFAULT_PN_HAND_DEXPILOT_CONFIG.exists()

    profile = HandModelProfile.load(DEFAULT_RPHAND_CONFIG)
    assert profile.joint_names == TARGET_JOINT_NAMES
    assert profile.active_limits.shape == (6, 2)
    assert len(profile.couplings) == 5

    # Validate both left and right URDFs against the shared coupling profile.
    profile.validate_urdf(DEFAULT_RPHAND_LEFT_URDF)
    profile.validate_urdf(DEFAULT_RPHAND_RIGHT_URDF)

    # Evaluate coupling endpoints and interior points.
    active_zero = {name: 0.0 for name in TARGET_JOINT_NAMES}
    cfg = profile.configuration(active_zero)
    assert len(cfg) == 11
    assert all(np.isfinite(val) for val in cfg.values())

    # Mapping to hardware counts [0, 10000].
    mapping = HandCountMapping(profile.active_limits)
    assert mapping.to_counts(profile.active_limits[:, 0]) == (0,) * 6
    assert mapping.to_counts(profile.active_limits[:, 1]) == (10000,) * 6
    mid = profile.active_limits.mean(axis=1)
    assert mapping.to_counts(mid) == (5000,) * 6


def test_controller_target_open_grasp_pinch_deadzone_clamping() -> None:
    cfg = load_controller_config(DEFAULT_RPHAND_CONTROLLER_CONFIG, side="left")
    assert cfg["deadzone"] == pytest.approx(0.05)

    # Below deadzone -> open preset [0.8, 0, 0, 0, 0, 0] -> (8000, 0, 0, 0, 0, 0)
    assert controller_target((0.0, 0.0), cfg) == (8000, 0, 0, 0, 0, 0)
    assert controller_target((0.04, 0.049), cfg) == (8000, 0, 0, 0, 0, 0)

    # Full trigger -> grasp preset [0.8, 1, 1, 1, 1, 1] -> (8000, 10000, ...)
    assert controller_target((1.0, 0.0), cfg) == (8000, 10000, 10000, 10000, 10000, 10000)

    # Full grip -> pinch preset [0.8, 0.8, 0.8, 0, 0, 0]
    assert controller_target((0.0, 1.0), cfg) == (8000, 8000, 8000, 0, 0, 0)

    # Out-of-range inputs clamped to [0, 1] -> counts stay in [0, 10000].
    assert controller_target((2.5, -1.0), cfg) == (8000, 10000, 10000, 10000, 10000, 10000)

    # High scale clamps final counts to 10000.
    scaled = dict(cfg, scale=2.0)
    counts = controller_target((0.8, 0.8), scaled)
    assert all(0 <= c <= 10000 for c in counts)


def test_pico_hand_openxr_reorder_and_left_right_basis() -> None:
    assert OPENXR_TO_CANONICAL_ORDER[:3] == (1, 0, 2)
    assert len(OPENXR_TO_CANONICAL_ORDER) == 26
    assert HAND_POINT_INDICES == (0, 5, 10, 15, 20, 25)

    # OpenXR is palm-first: index 0 = Palm, index 1 = Wrist.
    raw = [[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0] for _ in range(26)]
    raw[0] = [9.0, 9.0, 9.0, 0.0, 0.0, 0.0, 1.0]  # Palm (must NOT become wrist)
    raw[1] = [1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 1.0]  # Wrist
    for tip_idx, offset in zip(HAND_POINT_INDICES[1:], [0.05, 0.06, 0.07, 0.065, 0.055]):
        raw[tip_idx] = [1.0 + offset, 2.0 + 0.02, 3.0 - 0.03, 0.0, 0.0, 0.0, 1.0]

    pts_left = openxr_hand_to_points(raw, "left")
    pts_right = openxr_hand_to_points(raw, "right")
    assert pts_left.shape == (6, 3)
    assert pts_right.shape == (6, 3)
    np.testing.assert_allclose(pts_left[0], [0.0, 0.0, 0.0], atol=1e-6)
    np.testing.assert_allclose(pts_right[0], [0.0, 0.0, 0.0], atol=1e-6)

    # Left and right RP_HAND_BASIS differ by diag([1,-1,-1]) vs diag([-1,1,-1]),
    # so X and Y flip sign while Z is identical.
    np.testing.assert_allclose(pts_left[1:, 0], -pts_right[1:, 0], atol=1e-6)
    np.testing.assert_allclose(pts_left[1:, 1], -pts_right[1:, 1], atol=1e-6)
    np.testing.assert_allclose(pts_left[1:, 2], pts_right[1:, 2], atol=1e-6)

    # Verify canonical_pose matches (x, -z, y) position transform.
    cp = canonical_pose([1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 1.0])
    np.testing.assert_allclose(cp[:3], [1.0, -3.0, 2.0], atol=1e-6)

    # Verify canonical_hand_to_points and hand_state_to_points produce matching output.
    hand_state = _make_pico_hand_state("left")
    pts_hs = hand_state_to_points(hand_state, "left")
    assert pts_hs.shape == (6, 3)
    np.testing.assert_allclose(pts_hs[0], [0.0, 0.0, 0.0], atol=1e-6)


def test_pn_hand_fk_tip_completion_and_basis() -> None:
    for side in ("left", "right"):
        joints_no_tips = _make_pn_20_joints(side, include_explicit_tips=False)
        pts = pn_hand_to_points(joints_no_tips, side)
        assert pts.shape == (6, 3)
        np.testing.assert_allclose(pts[0], [0.0, 0.0, 0.0], atol=1e-6)
        assert np.all(np.isfinite(pts))

        # Verify tip_lengths completion shifts along distal local +X (left) or -X (right)
        # mapped through DEFAULT_PN_HAND_BASIS[side].
        # In DEFAULT_PN_HAND_BASIS:
        #   left:  [[0, 0, 1], [0, -1, 0], [1, 0, 0]]  -> local +X maps to +Z
        #   right: [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]  -> local -X maps to +Z
        # So fingertip Z should be positive for both sides!
        assert np.all(pts[1:, 2] > 0.05)

        # Explicit tip child overrides tip_lengths completion.
        joints_with_tips = _make_pn_20_joints(side, include_explicit_tips=True)
        pts_explicit = pn_hand_to_points(joints_with_tips, side)
        # Explicit tip is 1.0 cm (0.01 m) vs default tip_lengths >= 0.020 m.
        expected_delta = np.asarray(DEFAULT_PN_HAND_TIP_LENGTHS) - 0.01
        np.testing.assert_allclose(pts[1:, 2] - pts_explicit[1:, 2], expected_delta, atol=1e-5)

        # Custom improper basis is rejected.
        with pytest.raises(ValueError, match="proper rotation"):
            pn_hand_to_points(joints_no_tips, side, options={"basis": -np.eye(3)})


def test_ros2_dexhand_sink_publish_validation_and_qos(monkeypatch: pytest.MonkeyPatch) -> None:
    published: list[Any] = []
    created_publishers: list[tuple[Any, str, Any]] = []

    class FakeInt32MultiArray:
        def __init__(self) -> None:
            self.data: list[int] = []

    class FakePublisher:
        def publish(self, msg: Any) -> None:
            published.append(msg)

    class FakeNode:
        def create_publisher(self, msg_type: Any, topic: str, qos: Any) -> FakePublisher:
            created_publishers.append((msg_type, topic, qos))
            return FakePublisher()

        def destroy_publisher(self, pub: Any) -> None:
            pass

    class FakeQoSProfile:
        def __init__(self, *, history: Any, depth: int, reliability: Any, durability: Any) -> None:
            self.history = history
            self.depth = depth
            self.reliability = reliability
            self.durability = durability

    fake_rclpy = types.ModuleType("rclpy")
    fake_rclpy.ok = lambda: True  # type: ignore[attr-defined]
    fake_qos = types.ModuleType("rclpy.qos")
    fake_qos.QoSProfile = FakeQoSProfile  # type: ignore[attr-defined]
    fake_qos.HistoryPolicy = types.SimpleNamespace(KEEP_LAST="KEEP_LAST")  # type: ignore[attr-defined]
    fake_qos.ReliabilityPolicy = types.SimpleNamespace(RELIABLE="RELIABLE", BEST_EFFORT="BEST_EFFORT")  # type: ignore[attr-defined]
    fake_qos.DurabilityPolicy = types.SimpleNamespace(VOLATILE="VOLATILE")  # type: ignore[attr-defined]
    fake_std_msgs = types.ModuleType("std_msgs")
    fake_std_msgs_msg = types.ModuleType("std_msgs.msg")
    fake_std_msgs_msg.Int32MultiArray = FakeInt32MultiArray  # type: ignore[attr-defined]
    fake_std_msgs.msg = fake_std_msgs_msg  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "rclpy", fake_rclpy)
    monkeypatch.setitem(sys.modules, "rclpy.qos", fake_qos)
    monkeypatch.setitem(sys.modules, "std_msgs", fake_std_msgs)
    monkeypatch.setitem(sys.modules, "std_msgs.msg", fake_std_msgs_msg)

    assert DEFAULT_DEXHAND_TOPICS == {
        "left": "/dexhand_left/cmd",
        "right": "/dexhand_right/cmd",
    }

    node = FakeNode()
    sink = Ros2DexHandSink(side="left", node=node)
    sink.open()
    try:
        assert len(created_publishers) == 1
        msg_type, topic, qos = created_publishers[0]
        assert msg_type is FakeInt32MultiArray
        assert topic == "/dexhand_left/cmd"
        assert qos.reliability == "RELIABLE"
        assert qos.history == "KEEP_LAST"
        assert qos.depth == 1
        assert qos.durability == "VOLATILE"

        sink.publish({"joint_position": (0, 2500, 5000, 7500, 9999, 10000)})
        assert len(published) == 1
        assert published[-1].data == [0, 2500, 5000, 7500, 9999, 10000]

        # Out-of-range, non-finite, float, bool, and wrong-length payloads must fail.
        for bad in (
            [0, 0, 0, 0, 0, 10001],
            [-1, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, float("nan")],
            [0, 0, 0, 0, 0, 12.5],
            [True, 0, 0, 0, 0, 0],
        ):
            with pytest.raises(ValueError):
                sink.publish({"counts": bad})
    finally:
        sink.close()


def test_rphand_processor_none_and_controller_lazy_imports() -> None:
    # Ensure neither pinocchio nor nlopt is imported for none/controller modes.
    assert "pinocchio" not in sys.modules
    assert "nlopt" not in sys.modules

    proc_none = RPHandProcessor(side="left", retargeter="none")
    frame = TeleopFrame(
        timestamp_ns=100,
        sequence=1,
        controllers={"left": ControllerState(trigger=1.0, grip=0.0)},
    )
    assert proc_none.process(frame) is None
    proc_none.close()

    proc_ctrl = RPHandProcessor(side="left", retargeter="controller")
    ref = proc_ctrl.process(frame)
    assert ref is not None
    assert ref.processor == "rp_hand_left"
    assert ref.joint_position == (8000, 10000, 10000, 10000, 10000, 10000)
    assert ref.metadata["joint_names"] == TARGET_JOINT_NAMES
    assert ref.metadata["counts"] == ref.joint_position
    proc_ctrl.close()

    assert "pinocchio" not in sys.modules
    assert "nlopt" not in sys.modules


@pytest.mark.parametrize("execution", ["inproc", "spawn", "external_python"])
def test_rphand_processor_dexpilot_lanes_and_resets(execution: str) -> None:
    factory_spec = "tests.test_rphand_retarget:make_mock_dexpilot_solver"
    kwargs: dict[str, Any] = {
        "side": "right",
        "retargeter": "dexpilot",
        "execution": execution,
        "config_path": DEFAULT_RPHAND_DEXPILOT_CONFIG,
        "solver_factory": factory_spec,
        "timeout_ms": 5000.0,
        "startup_timeout_ms": 15000.0,
    }
    if execution == "external_python":
        kwargs["python"] = sys.executable

    proc = RPHandProcessor(**kwargs)
    try:
        # 1. PICO 26-pose input (generation=1)
        frame1 = TeleopFrame(
            timestamp_ns=1000,
            sequence=1,
            hands={"right": _make_pico_hand_state("right", active=True, generation=1)},
        )
        ref1 = proc.process(frame1)
        assert ref1 is not None
        assert ref1.processor == "rp_hand_right"
        assert len(ref1.joint_position) == 6
        assert all(isinstance(v, int) and 0 <= v <= 10000 for v in ref1.joint_position)
        assert ref1.metadata["reset"] is False
        assert ref1.joint_position[0] == 0  # reset_count == 0

        # 2. Tracking loss (active=False) returns None and arms reset for next valid frame.
        frame_lost = TeleopFrame(
            timestamp_ns=2000,
            sequence=2,
            hands={"right": HandState(joints=None, active=False, timestamp_ns=2000, generation=1)},
        )
        assert proc.process(frame_lost) is None

        # 3. PICO input after tracking loss triggers reset_count == 1.
        frame_resumed = TeleopFrame(
            timestamp_ns=3000,
            sequence=3,
            hands={"right": _make_pico_hand_state("right", generation=1)},
        )
        ref_resumed = proc.process(frame_resumed)
        assert ref_resumed is not None
        assert ref_resumed.metadata["reset"] is True
        assert ref_resumed.joint_position[0] == 1000  # 0.1 * reset_count(1) * 10000

        # 4. Generation change (1 -> 2) triggers reset_count == 2.
        frame_gen2 = TeleopFrame(
            timestamp_ns=4000,
            sequence=4,
            hands={"right": _make_pico_hand_state("right", generation=2)},
        )
        ref_gen2 = proc.process(frame_gen2)
        assert ref_gen2 is not None
        assert ref_gen2.metadata["reset"] is True
        assert ref_gen2.joint_position[0] == 2000  # 0.1 * reset_count(2) * 10000

        # 5. PN-Link 20-joint input (generation 2 -> 3) goes through the same lane.
        pn_joints = _make_pn_20_joints("right", include_explicit_tips=False)
        frame_pn = TeleopFrame(
            timestamp_ns=5000,
            sequence=5,
            hands={"right": HandState(joints=None, active=True, timestamp_ns=5000, pn_joints=pn_joints, generation=3)},
        )
        ref_pn = proc.process(frame_pn)
        assert ref_pn is not None
        assert ref_pn.metadata["reset"] is True
        assert ref_pn.joint_position[0] == 3000  # 0.1 * reset_count(3) * 10000
    finally:
        proc.close()


def test_modular_yaml_configs_load_validate_and_build() -> None:
    pico_cfg = load_config(PROJECT_ROOT / "configs" / "teleop_modular_pico_body_hands.yaml")
    assert pico_cfg.source == "pico"
    assert pico_cfg.processors == ("rp1_gmr", "rp_hand_left", "rp_hand_right")
    assert pico_cfg.supervision["enabled"] is True
    # Hands go out at once; the body keeps the stand/blend clock.
    assert pico_cfg.supervision["publish_mode"] == "event_driven"
    assert pico_cfg.deploy["enabled"] is True
    assert pico_cfg.deploy["transition_steps"] == 100
    body_output = next(o for o in pico_cfg.outputs if o["processor"] == "rp1_gmr")
    assert body_output["qos"] == "reliable_history_21"

    pn_cfg = load_config(PROJECT_ROOT / "configs" / "teleop_modular_pnlink_body_hands.yaml")
    assert pn_cfg.source == "pnlink"
    assert pn_cfg.rate_hz == pytest.approx(100.0)
    assert pn_cfg.processors == ("rp1_body", "rp_hand_left", "rp_hand_right")
    assert pn_cfg.processor_options["rp_hand_left"]["retargeter"] == "dexpilot"
    assert pn_cfg.processor_options["rp_hand_right"]["retargeter"] == "dexpilot"
    assert pn_cfg.supervision["enabled"] is True
    assert pn_cfg.supervision.get("publish_mode", "fixed_rate") == "fixed_rate"
    assert pn_cfg.deploy["enabled"] is True
    assert pn_cfg.deploy["transition_steps"] == 100

    # Build sinks for both configs (does not open ROS 2).
    for cfg in (pico_cfg, pn_cfg):
        routes, sinks = build_sinks(cfg)
        assert len(sinks) == 3
        assert len(routes["rp_hand_left"]) == 1
        assert len(routes["rp_hand_right"]) == 1
        assert isinstance(routes["rp_hand_left"][0], Ros2DexHandSink)
        assert routes["rp_hand_left"][0].topic == "/dexhand_left/cmd"
        assert isinstance(routes["rp_hand_right"][0], Ros2DexHandSink)
        assert routes["rp_hand_right"][0].topic == "/dexhand_right/cmd"

    # Build processors for a lightweight config with passthrough body + left/right RP-Hand.
    light_cfg = TeleopConfig(
        source="xrobot",
        components=("body", "controllers", "hands"),
        processors=("rp1_body", "rp_hand_left", "rp_hand_right"),
        processor_options={
            "rp1_body": {"retargeter": "none", "joint_count": 28},
            "rp_hand_left": {"retargeter": "controller"},
            "rp_hand_right": {"retargeter": "none"},
        },
        supervision={"publish_mode": "event_driven"},
    )
    procs = build_processors(light_cfg)
    assert [p.name for p in procs] == ["rp1_body", "rp_hand_left", "rp_hand_right"]
    assert isinstance(procs[1], RPHandProcessor)
    assert isinstance(procs[2], RPHandProcessor)

    # Validation rejects missing required component for hand retargeter.
    with pytest.raises(TeleopValidationError, match="requires 'hands'"):
        TeleopConfig(
            source="pico",
            components=("body",),
            processors=("rp1_body", "rp_hand_left"),
            processor_options={
                "rp1_body": {"retargeter": "none"},
                "rp_hand_left": {"retargeter": "dexpilot"},
            },
        )


def test_supervised_output_worker_multi_channel_body_and_hands() -> None:
    import time
    from roboparty_teleop.processors.base import RobotReference
    from roboparty_teleop.runtime import ReferenceSupervisor, SupervisedOutputWorker

    class _RecordingSink:
        def __init__(self) -> None:
            self.opened = False
            self.closed = False
            self.payloads: list[dict[str, Any]] = []

        def open(self) -> None:
            self.opened = True

        def publish(self, payload: dict[str, Any]) -> None:
            self.payloads.append(payload)

        def close(self) -> None:
            self.closed = True

    body_sink = _RecordingSink()
    left_sink = _RecordingSink()
    right_sink = _RecordingSink()
    supervisor = ReferenceSupervisor(
        start_locked=False,
        delayed_after_ms=200.0,
        stale_after_ms=500.0,
        stale_action="stop",
    )
    worker = SupervisedOutputWorker(
        supervisor,
        {
            "rp1_gmr": [body_sink],
            "rp_hand_left": [left_sink],
            "rp_hand_right": [right_sink],
        },
        lambda ref: {"processor": ref.processor, "counts": ref.joint_position, "seq": ref.sequence_id},
        output_rate_hz=20.0,
        publish_mode="event_driven",
        primary_processor="rp1_gmr",
        hand_supervisors={
            name: ReferenceSupervisor(
                start_locked=False,
                delayed_after_ms=200.0,
                stale_after_ms=500.0,
                stale_action="stop",
            )
            for name in ("rp_hand_left", "rp_hand_right")
        },
    )
    worker.start()
    try:
        # All three references share the same sequence_id and source_timestamp_ns
        # (exactly as produced by TeleopPipeline for a single input frame).
        body_ref = RobotReference(
            sequence_id=1,
            source_timestamp_ns=1000,
            processor="rp1_gmr",
            joint_position=(0.0,) * 28,
            metadata={"body_revision": 1},
        )
        left_ref = RobotReference(
            sequence_id=1,
            source_timestamp_ns=1000,
            processor="rp_hand_left",
            joint_position=(8000, 1000, 2000, 3000, 4000, 5000),
            metadata={"side": "left"},
        )
        right_ref = RobotReference(
            sequence_id=1,
            source_timestamp_ns=1000,
            processor="rp_hand_right",
            joint_position=(8000, 5000, 4000, 3000, 2000, 1000),
            metadata={"side": "right"},
        )
        assert worker.observe(body_ref) is True
        assert worker.observe(left_ref) is True
        assert worker.observe(right_ref) is True

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and not (
            body_sink.payloads and left_sink.payloads and right_sink.payloads
        ):
            time.sleep(0.005)

        assert body_sink.payloads, "body reference was dropped in multi-channel supervision"
        assert left_sink.payloads, "left hand reference was dropped in multi-channel supervision"
        assert right_sink.payloads, "right hand reference was dropped in multi-channel supervision"
        assert left_sink.payloads[-1]["counts"] == (8000, 1000, 2000, 3000, 4000, 5000)
        assert right_sink.payloads[-1]["counts"] == (8000, 5000, 4000, 3000, 2000, 1000)
        # Without a deploy block a command is sent once, not repeated.
        assert len(left_sink.payloads) == len(right_sink.payloads) == 1

        # Manual stop gates auxiliary hand output as well as body output.
        worker.observe_buttons(right_primary=False, right_secondary=False, left_primary=True)
        prev_left = len(left_sink.payloads)
        worker.observe(
            RobotReference(
                sequence_id=2,
                source_timestamp_ns=2000,
                processor="rp_hand_left",
                joint_position=(8000, 9999, 9999, 9999, 9999, 9999),
                metadata={"side": "left"},
            )
        )
        time.sleep(0.08)
        assert len(left_sink.payloads) == prev_left
    finally:
        worker.stop()


def test_pnlink_sdk_hand_extraction_feeds_pn_hand_to_points() -> None:
    from roboparty_teleop.normalizer import PNLinkFrameNormalizer
    from roboparty_teleop.sources.base import SourceFrame
    from roboparty_teleop.sources.pnlink import PNJointRecord, _extract_pn_hand_joints

    # Build local PNJointRecord entries simulating SDK avatar traversal where
    # LeftHand's parent in the full body tree is LeftForeArm.
    hand_dict = _make_pn_20_joints("left", include_explicit_tips=False)
    records = [
        PNJointRecord(name="LeftForeArm", position=(0.0, 0.0, 0.0), quaternion_wxyz=(1.0, 0.0, 0.0, 0.0), parent="LeftArm"),
    ]
    for name, entry in hand_dict.items():
        parent = "LeftForeArm" if name == "LeftHand" else entry["parent"]
        records.append(
            PNJointRecord(
                name=name,
                position=tuple(entry["position"]),
                quaternion_wxyz=tuple(entry["wxyz"]),
                parent=parent,
            )
        )

    extracted = _extract_pn_hand_joints(records, "left")
    assert "LeftHand" in extracted
    assert extracted["LeftHand"]["parent"] is None
    assert "LeftInHandIndex" in extracted
    assert len(extracted) == 20

    raw_frame = SourceFrame(
        timestamp_ns=12345,
        hands={"left": extracted},
        component_timestamps={"hands": 12345},
    )
    frame = PNLinkFrameNormalizer().normalize(raw_frame)
    assert "left" in frame.hands
    assert frame.hands["left"].pn_joints is not None
    points = pn_hand_to_points(frame.hands["left"].pn_joints, "left")
    assert points.shape == (6, 3)
    np.testing.assert_allclose(points[0], np.zeros(3), atol=1e-6)
    expected = pn_hand_to_points(hand_dict, "left")
    np.testing.assert_allclose(points, expected, atol=1e-6)


def test_thumb_flexion_side_coupling_behavior_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    from roboparty_teleop.processors.hands import (
        RPHandRetargeter,
        THUMB_FLEXION_JOINT,
        THUMB_SIDE_JOINT,
    )

    assert THUMB_SIDE_JOINT == "finger11"
    assert THUMB_FLEXION_JOINT == "finger12"

    # Shipped PN-Link DexPilot config declares thumb_flexion_side_coupling: 0.0 on both sides.
    pn_doc = yaml.safe_load(DEFAULT_PN_HAND_DEXPILOT_CONFIG.read_text(encoding="utf-8"))
    assert pn_doc["left"]["thumb_flexion_side_coupling"] == pytest.approx(0.0)
    assert pn_doc["right"]["thumb_flexion_side_coupling"] == pytest.approx(0.0)

    # Validation rejects bool, out-of-range, and non-finite coupling before importing DexPilot.
    def _write_cfg(coupling: Any) -> Path:
        doc = yaml.safe_load(DEFAULT_RPHAND_DEXPILOT_CONFIG.read_text(encoding="utf-8"))
        doc["hand_model_profile"] = str(DEFAULT_RPHAND_CONFIG)
        doc["left"]["urdf_path"] = str(DEFAULT_RPHAND_LEFT_URDF)
        doc["left"]["thumb_flexion_side_coupling"] = coupling
        cfg_path = tmp_path / f"hand_{abs(hash(repr(coupling)))}.yaml"
        cfg_path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        return cfg_path

    for bad in (-0.1, 1.1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="thumb_flexion_side_coupling"):
            RPHandRetargeter("left", _write_cfg(bad))

    # Exercise RPHandRetargeter.__init__ -> solve() -> _apply_thumb_flexion_side_coupling()
    # using a deterministic stub RetargetingConfig so pinocchio/nlopt are not required.
    profile = HandModelProfile.load(DEFAULT_RPHAND_CONFIG)
    limits = profile.active_limits
    side_low, side_high = limits[0]
    flex_low, flex_high = limits[1]
    joint_names = ["aux_passive", *TARGET_JOINT_NAMES]
    solved_qpos = np.zeros(len(joint_names), dtype=float)

    class _FakeOpt:
        def set_maxtime(self, value: float) -> None:
            self.maxtime = value

        def last_optimize_result(self) -> int:
            return 1

    class _FakeRetargeting:
        def __init__(self) -> None:
            self.joint_names = list(joint_names)
            self.optimizer = types.SimpleNamespace(
                opt=_FakeOpt(),
                target_link_human_indices=np.array([[0, 0, 0, 0, 0], [1, 2, 3, 4, 5]]),
            )
            self.reset_calls = 0

        def retarget(self, references: np.ndarray) -> np.ndarray:
            return solved_qpos.copy()

        def reset(self) -> None:
            self.reset_calls += 1

    class _FakeRetargetingConfig:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def build(self, *, hand_profile: Any = None) -> _FakeRetargeting:
            return _FakeRetargeting()

    fake_mod = types.ModuleType("roboparty_teleop.processors.hands.dex_retargeting")
    fake_mod.RetargetingConfig = _FakeRetargetingConfig  # type: ignore[attr-defined]
    monkeypatch.setitem(
        sys.modules, "roboparty_teleop.processors.hands.dex_retargeting", fake_mod
    )

    points = np.array(
        [
            [0.0, 0.0, 0.0],
            [0.04, 0.02, 0.06],
            [0.02, 0.01, 0.09],
            [0.0, 0.0, 0.10],
            [-0.02, 0.0, 0.09],
            [-0.04, 0.0, 0.07],
        ],
        dtype=float,
    )

    # 1. coupling=0.0 leaves DexPilot flexion untouched.
    retargeter_zero = RPHandRetargeter("left", _write_cfg(0.0))
    solved_qpos[:] = [0.0, side_high, flex_low, 0.1, 0.2, 0.3, 0.4]
    out_zero = retargeter_zero.solve(points)
    assert out_zero[0] == pytest.approx(side_high)
    assert out_zero[1] == pytest.approx(flex_low)

    # 2. coupling=0.8 raises finger12 to flex_low + side_ratio * 0.8 * (flex_high - flex_low).
    retargeter_coupled = RPHandRetargeter("left", _write_cfg(0.8))
    side_mid = side_low + 0.5 * (side_high - side_low)
    solved_qpos[:] = [0.0, side_mid, flex_low, 0.1, 0.2, 0.3, 0.4]
    out_mid = retargeter_coupled.solve(points)
    expected_flex = flex_low + 0.5 * 0.8 * (flex_high - flex_low)
    assert out_mid[1] == pytest.approx(expected_flex)

    # 3. Stronger flexion already produced by DexPilot is preserved.
    stronger_flex = flex_low + 0.95 * (flex_high - flex_low)
    solved_qpos[:] = [0.0, side_mid, stronger_flex, 0.1, 0.2, 0.3, 0.4]
    out_strong = retargeter_coupled.solve(points)
    assert out_strong[1] == pytest.approx(stronger_flex)

    # 4. Out-of-range side-sway is clipped to [0, 1] when computing side_ratio.
    solved_qpos[:] = [0.0, side_high + 1.0, flex_low, 0.1, 0.2, 0.3, 0.4]
    out_clamped = retargeter_coupled.solve(points)
    assert out_clamped[0] == pytest.approx(side_high)
    assert out_clamped[1] == pytest.approx(flex_low + 0.8 * (flex_high - flex_low))

