import threading
import time
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from roboparty_teleop.contract import BODY_JOINT_NAMES, HAND_JOINT_NAMES, HandState, PoseState, TeleopFrame
from roboparty_teleop.visualization import (
    AsyncMjviserObserver,
    GMRHealthConfig,
    GMRHealthMonitor,
    GMRHealthSnapshot,
    GMRStreamState,
    MjviserBackend,
    PICO_BODY_COLOR,
    PICO_HAND_SIDE_COLORS,
    RobotVisualizationConfig,
    VisualizationSnapshot,
    hands_from_frame,
    hands_to_draw,
    load_robot_visualization_config,
)


def _snapshot(sequence=1):
    pose = ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0))
    return VisualizationSnapshot(
        sequence_id=sequence,
        source_timestamp_ns=sequence * 10,
        robot_qpos=(0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0) + (0.1,) * 24,
        robot_body_names=tuple(f"body_{index}" for index in range(27)),
        robot_body_position=((0.0, 0.0, 0.0),) * 27,
        robot_body_orientation=((1.0, 0.0, 0.0, 0.0),) * 27,
        normalized_body={"Pelvis": pose},
        scaled_body={"Pelvis": pose},
    )


def test_robot_visualization_config_resolves_relative_mjcf(tmp_path):
    config_path = tmp_path / "rp1.yaml"
    config_path.write_text(
        """robot:
  name: rp1-test
  mjcf_path: models/rp1.xml
  joint_names: [hip]
  body_names: [base_link, foot]
  tracked_body_name: base_link
  port: 8080
  layers:
    normalized_body: true
    scaled_body: false
    robot_reference: true
""",
        encoding="utf-8",
    )
    config = load_robot_visualization_config(config_path)
    assert config.mjcf_path == (tmp_path / "models/rp1.xml").resolve()
    assert config.joint_names == ("hip",)
    assert not config.layers.scaled_body
    assert config.layers.pico_hands is True


def test_robot_visualization_config_loads_gmr_health_thresholds(tmp_path):
    config_path = tmp_path / "rp1.yaml"
    config_path.write_text(
        """name: rp1
mjcf_path: rp1.xml
joint_names: [hip]
body_names: [base]
gmr_health:
  delayed_after_ms: 80
  stale_after_ms: 240
  rate_window_s: 2
""",
        encoding="utf-8",
    )
    health = load_robot_visualization_config(config_path).gmr_health
    assert health == GMRHealthConfig(
        delayed_after_ms=80, stale_after_ms=240, rate_window_s=2
    )


def test_robot_visualization_config_rejects_invalid_names(tmp_path):
    config_path = tmp_path / "bad.yaml"
    config_path.write_text(
        "name: rp1\nmjcf_path: rp1.xml\njoint_names: [hip, hip]\nbody_names: [base]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicates"):
        load_robot_visualization_config(config_path)


def _hand_poses():
    return {
        name: ((0.01 * index, 0.2, 1.0), (1.0, 0.0, 0.0, 0.0))
        for index, name in enumerate(HAND_JOINT_NAMES)
    }


def test_snapshot_defaults_hands_empty_and_accepts_optional_pico_hands():
    assert _snapshot().hands == {}
    snapshot = VisualizationSnapshot(
        sequence_id=1,
        source_timestamp_ns=2,
        robot_qpos=(0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0) + (0.1,) * 28,
        robot_body_names=tuple(f"body_{index}" for index in range(31)),
        robot_body_position=((0.0, 0.0, 0.0),) * 31,
        robot_body_orientation=((1.0, 0.0, 0.0, 0.0),) * 31,
        hands={"left": _hand_poses()},
    )
    assert len(snapshot.robot_qpos) == 35
    assert set(snapshot.hands["left"]) == set(HAND_JOINT_NAMES)
    assert "right" not in snapshot.hands


def test_hands_to_draw_hides_when_layer_disabled_or_inactive():
    drawn = hands_to_draw({"left": _hand_poses()}, enabled=False)
    assert drawn == {"left": None, "right": None}
    drawn = hands_to_draw({"left": _hand_poses()}, enabled=True)
    assert drawn["left"] is not None
    assert drawn["left"].shape == (26, 3)
    assert drawn["right"] is None


def test_hands_from_frame_keeps_active_left_and_drops_inactive_right():
    joints = tuple(
        PoseState((0.01 * index, 0.1, 1.0), (1.0, 0.0, 0.0, 0.0), timestamp_ns=5)
        for index in range(26)
    )
    frame = TeleopFrame(
        timestamp_ns=5,
        hands={
            "left": HandState(joints, True, 5),
            "right": HandState(joints, False, 5),
        },
    )
    hands = hands_from_frame(frame)
    assert set(hands["left"]) == set(HAND_JOINT_NAMES)
    assert "right" not in hands


def test_robot_visualization_config_can_disable_pico_hands(tmp_path):
    config_path = tmp_path / "rp1.yaml"
    config_path.write_text(
        """name: rp1
mjcf_path: rp1.xml
joint_names: [hip]
body_names: [base]
layers:
  pico_hands: false
""",
        encoding="utf-8",
    )
    assert load_robot_visualization_config(config_path).layers.pico_hands is False


def test_mjviser_skips_pico_hands_when_layer_disabled():
    backend = object.__new__(MjviserBackend)
    backend.config = SimpleNamespace(layers=SimpleNamespace(pico_hands=False))
    backend._point_handles = {}
    backend._line_handles = {}
    scene = SimpleNamespace(clouds=[], lines=[])
    scene.add_point_cloud = lambda name, **kwargs: scene.clouds.append(name) or SimpleNamespace()
    scene.add_line_segments = lambda name, **kwargs: scene.lines.append(name) or SimpleNamespace()
    backend.server = SimpleNamespace(scene=scene)
    values = _snapshot()
    snapshot = VisualizationSnapshot(
        sequence_id=values.sequence_id,
        source_timestamp_ns=values.source_timestamp_ns,
        robot_qpos=values.robot_qpos,
        robot_body_names=values.robot_body_names,
        robot_body_position=values.robot_body_position,
        robot_body_orientation=values.robot_body_orientation,
        hands={"left": _hand_poses()},
    )
    backend._render_pico_hands(snapshot)
    assert scene.clouds == []
    assert scene.lines == []


def test_mjviser_draws_and_hides_pico_hand_skeletons():
    backend = object.__new__(MjviserBackend)
    backend.config = SimpleNamespace(layers=SimpleNamespace(pico_hands=True))
    backend._point_handles = {}
    backend._line_handles = {}
    handles = {}

    class Scene:
        def add_point_cloud(self, name, **kwargs):
            handle = SimpleNamespace(name=name, visible=True, points=kwargs["points"], colors=kwargs["colors"])
            handles[name] = handle
            return handle

        def add_line_segments(self, name, **kwargs):
            handle = SimpleNamespace(name=name, visible=True, points=kwargs["points"], colors=kwargs["colors"])
            handles[name] = handle
            return handle

    backend.server = SimpleNamespace(scene=Scene())
    values = _snapshot()
    snapshot = VisualizationSnapshot(
        sequence_id=values.sequence_id,
        source_timestamp_ns=values.source_timestamp_ns,
        robot_qpos=values.robot_qpos,
        robot_body_names=values.robot_body_names,
        robot_body_position=values.robot_body_position,
        robot_body_orientation=values.robot_body_orientation,
        hands={"left": _hand_poses()},
    )
    backend._render_pico_hands(snapshot)
    assert handles["/human/pico_hands/left/points"].points.shape == (26, 3)
    assert handles["/human/pico_hands/left/bones"].points.shape == (25, 2, 3)
    np.testing.assert_array_equal(
        handles["/human/pico_hands/left/points"].colors[0], PICO_HAND_SIDE_COLORS["left"]
    )
    np.testing.assert_array_equal(
        handles["/human/pico_hands/left/bones"].colors[0, 0], PICO_HAND_SIDE_COLORS["left"]
    )
    empty = VisualizationSnapshot(
        sequence_id=values.sequence_id,
        source_timestamp_ns=values.source_timestamp_ns,
        robot_qpos=values.robot_qpos,
        robot_body_names=values.robot_body_names,
        robot_body_position=values.robot_body_position,
        robot_body_orientation=values.robot_body_orientation,
    )
    backend._render_pico_hands(empty)
    assert handles["/human/pico_hands/left/points"].visible is False
    assert handles["/human/pico_hands/left/bones"].visible is False


def test_mjviser_draws_raw_pico_body_bones():
    backend = object.__new__(MjviserBackend)
    backend.config = SimpleNamespace(layers=SimpleNamespace(normalized_body=True))
    backend._point_handles = {}
    backend._line_handles = {}
    handles = {}

    class Scene:
        def add_point_cloud(self, name, **kwargs):
            handle = SimpleNamespace(name=name, visible=True, points=kwargs["points"], colors=kwargs["colors"])
            handles[name] = handle
            return handle

        def add_line_segments(self, name, **kwargs):
            handle = SimpleNamespace(name=name, visible=True, points=kwargs["points"], colors=kwargs["colors"])
            handles[name] = handle
            return handle

    backend.server = SimpleNamespace(scene=Scene())
    values = _snapshot()
    body = {
        name: ((float(index), 0.0, 1.0), (1.0, 0.0, 0.0, 0.0))
        for index, name in enumerate(BODY_JOINT_NAMES)
    }
    snapshot = VisualizationSnapshot(
        sequence_id=values.sequence_id,
        source_timestamp_ns=values.source_timestamp_ns,
        robot_qpos=values.robot_qpos,
        robot_body_names=values.robot_body_names,
        robot_body_position=values.robot_body_position,
        robot_body_orientation=values.robot_body_orientation,
        normalized_body=body,
    )
    backend._render_pico_body(snapshot)
    assert handles["/human/normalized/points"].points.shape == (24, 3)
    assert handles["/human/normalized/bones"].points.shape == (23, 2, 3)
    np.testing.assert_array_equal(
        handles["/human/normalized/points"].colors[0], PICO_BODY_COLOR
    )
    backend.config.layers = SimpleNamespace(normalized_body=False)
    backend._render_pico_body(snapshot)
    assert handles["/human/normalized/points"].visible is False
    assert handles["/human/normalized/bones"].visible is False


def test_snapshot_copies_mutable_pose_data_and_rejects_nonfinite():
    position = [0.0, 0.0, 1.0]
    values = _snapshot()
    snapshot = VisualizationSnapshot(
        sequence_id=1, source_timestamp_ns=2,
        robot_qpos=values.robot_qpos, robot_body_names=values.robot_body_names,
        robot_body_position=values.robot_body_position,
        robot_body_orientation=values.robot_body_orientation,
        normalized_body={"Pelvis": [position, [1, 0, 0, 0]]},
    )
    position[2] = 9.0
    assert snapshot.normalized_body["Pelvis"][0][2] == 1.0
    with pytest.raises(ValueError, match="non-finite"):
        VisualizationSnapshot(
            sequence_id=1, source_timestamp_ns=2,
            robot_qpos=(float("nan"),) * 31,
            robot_body_names=values.robot_body_names,
            robot_body_position=values.robot_body_position,
            robot_body_orientation=values.robot_body_orientation,
        )


def test_snapshot_from_rp1_requires_and_copies_fk_contract():
    values = _snapshot()

    class Body:
        def to_named_pose_dict(self):
            return {"Pelvis": [[0, 0, 1], [1, 0, 0, 0]]}

    class Frame:
        body = Body()
        sequence_id = 3
        source_timestamp_ns = 40

    class Reference:
        sequence_id = 3
        source_timestamp_ns = 40
        root_position = values.robot_qpos[:3]
        root_orientation = values.robot_qpos[3:7]
        joint_position = values.robot_qpos[7:]
        body_position = [list(row) for row in values.robot_body_position]
        body_orientation = [list(row) for row in values.robot_body_orientation]
        metadata = {"body_names": list(values.robot_body_names)}

    snapshot = VisualizationSnapshot.from_rp1(
        Frame(), Reference(), scaled_body={"Pelvis": [[0, 0, 0.9], [1, 0, 0, 0]]}
    )
    assert len(snapshot.robot_qpos) == 31
    assert len(snapshot.robot_body_names) == 27
    assert snapshot.hands == {}
    Reference.body_position[0][0] = 99
    assert snapshot.robot_body_position[0][0] == 0

    Reference.body_position = None
    with pytest.raises(ValueError, match="requires FK"):
        VisualizationSnapshot.from_rp1(Frame(), Reference())


def test_gmr_health_uses_arrival_time_and_changes_color_without_qpos_changes():
    now = [0.0]
    monitor = GMRHealthMonitor(
        GMRHealthConfig(delayed_after_ms=100, stale_after_ms=200),
        clock=lambda: now[0],
    )
    assert monitor.snapshot().state is GMRStreamState.STARTING

    monitor.observe(sequence_id=7, source_timestamp_ns=123)
    now[0] = 0.050
    live = monitor.snapshot()
    assert live.state is GMRStreamState.LIVE
    assert live.age_ms == pytest.approx(50)
    assert live.status_color == live.latency_color == "#22c55e"

    # Re-submitting the same envelope is an old cached reference, even though
    # a transport loop may have delivered it again.
    now[0] = 0.075
    assert monitor.observe(sequence_id=7, source_timestamp_ns=123) is False

    now[0] = 0.150
    delayed = monitor.snapshot()
    assert delayed.state is GMRStreamState.DELAYED
    assert delayed.status_color == delayed.latency_color == "#f59e0b"

    now[0] = 0.250
    stale = monitor.snapshot()
    assert stale.state is GMRStreamState.STALE
    assert stale.status_color == stale.latency_color == "#ef4444"
    assert stale.sequence_id == 7
    assert stale.source_timestamp_ns == 123


def test_gmr_health_rate_and_error_lifecycle():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe(sequence_id=1, source_timestamp_ns=10)
    now[0] = 0.020
    monitor.observe(sequence_id=2, source_timestamp_ns=20)
    now[0] = 0.040
    monitor.observe(sequence_id=3, source_timestamp_ns=30)
    assert monitor.snapshot().rate_hz == pytest.approx(50.0)
    monitor.set_error("retarget failed")
    assert monitor.snapshot().state is GMRStreamState.ERROR
    assert monitor.snapshot().error_message == "retarget failed"
    now[0] = 0.060
    monitor.observe(sequence_id=4, source_timestamp_ns=40)
    assert monitor.snapshot().state is GMRStreamState.LIVE
    assert monitor.snapshot().error_message is None


def test_gmr_health_one_second_max_captures_gaps_before_arrival_and_holds_value():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe(sequence_id=1, source_timestamp_ns=10)
    # No viewer tick during this gap: the next arrival must capture its peak.
    now[0] = 0.8
    monitor.observe(sequence_id=2, source_timestamp_ns=20)
    assert monitor.snapshot().age_max_1s_ms is None
    now[0] = 1.01
    health = monitor.snapshot()
    assert health.age_max_1s_ms == pytest.approx(800)
    assert health.age_max_1s_color == "#ef4444"
    now[0] = 1.05
    monitor.observe(sequence_id=3, source_timestamp_ns=30)
    assert monitor.snapshot().state is GMRStreamState.LIVE
    # Recovery does not erase the preceding second's peak.
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(800)
    now[0] = 1.9
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(800)
    now[0] = 2.0
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(950)


def test_gmr_health_one_second_max_splits_long_gaps_at_boundaries():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe(sequence_id=1, source_timestamp_ns=10)
    now[0] = 3.25
    health = monitor.snapshot()
    assert health.age_ms == pytest.approx(3250)
    assert health.age_max_1s_ms == pytest.approx(3000)
    # Duplicate envelopes cannot reset either the live age or the window peak.
    assert not monitor.observe(sequence_id=1, source_timestamp_ns=10)
    now[0] = 4.0
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(4000)


def test_gmr_health_one_second_max_waits_for_data_and_uses_peak_color():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    now[0] = 2.0
    assert monitor.snapshot().age_max_1s_ms is None
    for index in range(20):
        now[0] = 2.0 + index * 0.05
        monitor.observe(sequence_id=index, source_timestamp_ns=index)
    now[0] = 3.0
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(50)
    assert monitor.snapshot().age_max_1s_color == "#22c55e"
    monitor.set_error("failure")
    assert monitor.snapshot().state is GMRStreamState.ERROR
    assert monitor.snapshot().age_max_1s_ms == pytest.approx(50)


def test_mjviser_health_markdown_colors_state_and_latency():
    backend = object.__new__(MjviserBackend)
    backend._health = SimpleNamespace(content="")
    backend.set_health(
        GMRHealthSnapshot(
            state=GMRStreamState.DELAYED,
            age_ms=135.25,
            rate_hz=48.8,
            sequence_id=12,
            source_timestamp_ns=1234,
            status_color="#f59e0b",
            latency_color="#f59e0b",
            age_max_1s_ms=180.5,
            age_max_1s_color="#f59e0b",
            pico_age_max_1s_ms=25.3,
            gmr_duration_max_1s_ms=12.5,
        )
    )
    assert "color: '#f59e0b'" in backend._health.content
    assert "DELAYED" in backend._health.content
    assert "reference age max (1 s)" in backend._health.content
    assert "180.5 ms" in backend._health.content
    assert "135.2 ms" not in backend._health.content
    assert "48.8 Hz" in backend._health.content
    assert "PICO input age max (1 s): `25.3 ms`" in backend._health.content
    assert "GMR solve time max (1 s): `12.5 ms`" in backend._health.content


def test_pico_age_maximum_grows_without_samples_while_gmr_maximum_expires():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    def pico(stamp):
        return SimpleNamespace(body=[1], body_timestamp_ns=stamp)

    now[0] = 0.1
    monitor.observe_pico_frame(pico(1))
    monitor.observe_gmr_duration(8)
    now[0] = 0.4
    # Cached polling does not reset age. The next real update captures its gap.
    monitor.observe_pico_frame(pico(1))
    monitor.observe_pico_frame(pico(2))
    monitor.observe_gmr_duration(12)
    assert monitor.snapshot().pico_age_max_1s_ms is None
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(600)
    assert monitor.snapshot().gmr_duration_max_1s_ms == pytest.approx(12)
    now[0] = 1.2
    monitor.observe_pico_frame(pico(3))
    monitor.observe_gmr_duration(3)
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(600)
    now[0] = 2.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(800)
    assert monitor.snapshot().gmr_duration_max_1s_ms == pytest.approx(3)
    now[0] = 4.5
    # Most recently completed window ends at t=4, 2.8s after the last update.
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(2800)
    assert monitor.snapshot().gmr_duration_max_1s_ms is None


@pytest.mark.parametrize("stamp, received", [
    (0, 1_800_000_000_000_000_000),
    (12345, 1_800_000_000_000_000_000),
    (1_800_000_000_000_000_000, 0),
    (1_800_000_000_000_000_000, 1_799_999_999_999_000_000),
])
def test_pico_age_uses_host_clock_regardless_of_device_epoch_or_wall_clock(stamp, received):
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe_pico_frame(SimpleNamespace(
        body=[1], body_timestamp_ns=stamp, received_wall_time_ns=received,
        timestamp_ns=1_800_000_000_000_000_000,
        component_timestamps={"body": 1_800_000_000_000_000_000},
    ))
    monitor.observe_gmr_duration(float("nan"))
    monitor.observe_gmr_duration(-1)
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(1000)
    assert monitor.snapshot().gmr_duration_max_1s_ms is None


def test_pico_age_absent_body_waits_initially_and_does_not_reset_after_first_sample():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe_pico_frame(SimpleNamespace(body=None))
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms is None
    monitor.observe_pico_frame(SimpleNamespace(body=[1], body_timestamp_ns=1))
    now[0] = 1.9
    monitor.observe_pico_frame(SimpleNamespace(body=None))
    now[0] = 2.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(1000)
    now[0] = 3.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(2000)


def test_pico_age_unchanged_body_ignores_auxiliary_updates_and_receipt_time():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    sample = SimpleNamespace(body=[1], body_timestamp_ns=0, imu_timestamps=[0])
    monitor.observe_pico_frame(sample)
    now[0] = 0.9
    monitor.observe_pico_frame(SimpleNamespace(
        body=[1], body_timestamp_ns=0, imu_timestamps=[0],
        timestamp_ns=99, hands={"left": [9]}, controllers={"right": [7]},
        received_wall_time_ns=999, received_monotonic_ns=999,
    ))
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(1000)


@pytest.mark.parametrize("initial_stamp, updated", [
    (0, SimpleNamespace(body=[2], body_timestamp_ns=0, imu_timestamps=[0])),
    (0, SimpleNamespace(body=[1], body_timestamp_ns=0, imu_timestamps=[2])),
    (2, SimpleNamespace(body=[1], body_timestamp_ns=1, imu_timestamps=[0])),
])
def test_pico_age_new_body_payload_imu_or_clock_resets_host_age(initial_stamp, updated):
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe_pico_frame(SimpleNamespace(body=[1], body_timestamp_ns=initial_stamp, imu_timestamps=[0]))
    now[0] = 0.8
    # Includes clocks which reset/backtrack; only the local observation is timed.
    monitor.observe_pico_frame(updated)
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(800)


def test_pico_age_accumulates_peak_at_arrival_even_without_viewer_ticks():
    now = [0.0]
    monitor = GMRHealthMonitor(clock=lambda: now[0])
    monitor.observe_pico_frame(SimpleNamespace(body=[1], body_timestamp_ns=1))
    now[0] = 0.85
    monitor.observe_pico_frame(SimpleNamespace(body=[1], body_timestamp_ns=2))
    now[0] = 1.0
    assert monitor.snapshot().pico_age_max_1s_ms == pytest.approx(850)


def test_pico_max_is_observed_before_latest_frame_buffer_discards_samples(tmp_path):
    from roboparty_teleop.runner import UnifiedTeleopRunner
    from roboparty_teleop.runtime.latest_frame import LatestFrameBuffer

    config = RobotVisualizationConfig(
        name="rp1", mjcf_path=tmp_path / "rp1.xml",
        joint_names=("hip",), body_names=("base",),
    )
    observer = AsyncMjviserObserver(config)
    now = [0.0]
    observer._health_monitor = GMRHealthMonitor(clock=lambda: now[0])
    runner = object.__new__(UnifiedTeleopRunner)
    runner._observers = [observer]
    runner._source_sinks = []
    runner._supervisor_worker = None
    runner._buffer = LatestFrameBuffer()
    for index, arrival_s in enumerate((0.0, 0.8, 0.9)):
        now[0] = arrival_s
        runner._buffer_native_frame(SimpleNamespace(
            body=[1], body_timestamp_ns=index, received_monotonic_ns=1,
        ))
    now[0] = 1.0
    assert observer.health.pico_age_max_1s_ms == pytest.approx(800)


def test_mjviser_colors_final_supervisor_state_separately():
    backend = object.__new__(MjviserBackend)
    backend._supervisor_status = SimpleNamespace(content="")
    backend.set_supervisor_status(
        "Supervisor MANUAL_STOP; final output blocked",
        color="#ef4444",
    )
    assert "color: '#ef4444'" in backend._supervisor_status.content
    assert "MANUAL_STOP" in backend._supervisor_status.content


def test_robot_visualization_config_expands_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("VIEWER_MODEL_DIR", str(tmp_path / "models"))
    config_path = tmp_path / "robot.yaml"
    config_path.write_text(
        "name: rp1\nmjcf_path: ${VIEWER_MODEL_DIR}/rp1.xml\njoint_names: [hip]\nbody_names: [base]\n",
        encoding="utf-8",
    )
    assert load_robot_visualization_config(config_path).mjcf_path == (tmp_path / "models/rp1.xml").resolve()
    monkeypatch.delenv("VIEWER_MODEL_DIR")
    with pytest.raises(ValueError, match="undefined environment"):
        load_robot_visualization_config(config_path)


def test_async_observer_is_latest_only_and_submit_does_not_wait(tmp_path):
    config_path = tmp_path / "robot.yaml"
    config_path.write_text(
        "name: rp1\nmjcf_path: rp1.xml\njoint_names: [hip]\nbody_names: [base]\n",
        encoding="utf-8",
    )
    config = load_robot_visualization_config(config_path)
    first_render_started = threading.Event()
    release_first_render = threading.Event()

    class SlowBackend:
        def __init__(self, _config): self.rendered = []
        def render(self, snapshot):
            self.rendered.append(snapshot.sequence_id)
            if len(self.rendered) == 1:
                first_render_started.set()
                release_first_render.wait(1.0)
        def close(self): pass

    backend = SlowBackend(config)
    observer = AsyncMjviserObserver(config, backend_factory=lambda _: backend, render_hz=1000)
    observer.start()
    observer.submit(_snapshot(1))
    assert first_render_started.wait(1.0)
    producer_done = threading.Event()

    def produce():
        for sequence in range(2, 1002):
            observer.submit(_snapshot(sequence))
        producer_done.set()

    producer = threading.Thread(target=produce)
    producer.start()
    assert producer_done.wait(0.5), "submit blocked behind the slow renderer"
    release_first_render.set()
    deadline = time.monotonic() + 1.0
    while 1001 not in backend.rendered and time.monotonic() < deadline:
        time.sleep(0.005)
    observer.close()
    producer.join()
    assert backend.rendered[-1] == 1001
    assert len(backend.rendered) <= 3


def test_async_observer_refreshes_health_until_stale_without_new_snapshot(tmp_path):
    config = RobotVisualizationConfig(
        name="rp1",
        mjcf_path=tmp_path / "rp1.xml",
        joint_names=("hip",),
        body_names=("base",),
        gmr_health=GMRHealthConfig(delayed_after_ms=20, stale_after_ms=40),
    )

    class HealthBackend:
        def __init__(self):
            self.states = []

        def render(self, _snapshot):
            pass

        def set_health(self, health):
            self.states.append(health.state)

        def close(self):
            pass

    backend = HealthBackend()
    observer = AsyncMjviserObserver(
        config, backend_factory=lambda _: backend, render_hz=200
    )
    observer.start()
    observer.submit(_snapshot())
    deadline = time.monotonic() + 1.0
    while GMRStreamState.STALE not in backend.states and time.monotonic() < deadline:
        time.sleep(0.005)
    observer.close()
    assert GMRStreamState.LIVE in backend.states
    assert GMRStreamState.DELAYED in backend.states
    assert GMRStreamState.STALE in backend.states


def test_pipeline_and_supervisor_status_use_independent_viewer_channels(tmp_path):
    config = RobotVisualizationConfig(
        name="rp1",
        mjcf_path=tmp_path / "rp1.xml",
        joint_names=("hip",),
        body_names=("base",),
    )

    class StatusBackend:
        def __init__(self):
            self.pipeline = []
            self.supervisor = []

        def set_status(self, message):
            self.pipeline.append(message)

        def set_supervisor_status(self, message, *, color):
            self.supervisor.append((message, color))

        def close(self):
            pass

    backend = StatusBackend()
    observer = AsyncMjviserObserver(
        config, backend_factory=lambda _: backend, render_hz=200
    )
    observer.start()
    observer.set_status("PICO Body stale")
    observer.set_supervisor_status("final output blocked", color="#ef4444")
    _wait_deadline = time.monotonic() + 1.0
    while (
        (not backend.pipeline or not backend.supervisor)
        and time.monotonic() < _wait_deadline
    ):
        time.sleep(0.005)
    observer.close()
    assert backend.pipeline == ["PICO Body stale"]
    assert backend.supervisor == [("final output blocked", "#ef4444")]


def test_async_observer_isolates_backend_failure(tmp_path):
    config_path = tmp_path / "robot.yaml"
    config_path.write_text(
        "name: rp1\nmjcf_path: rp1.xml\njoint_names: [hip]\nbody_names: [base]\n",
        encoding="utf-8",
    )
    config = load_robot_visualization_config(config_path)
    observer = AsyncMjviserObserver(
        config, backend_factory=lambda _: (_ for _ in ()).throw(RuntimeError("viewer failed"))
    )
    observer.start()
    observer.submit(_snapshot())
    deadline = time.monotonic() + 1.0
    while observer.error is None and time.monotonic() < deadline:
        time.sleep(0.005)
    assert isinstance(observer.error, RuntimeError)
    observer.raise_if_failed()  # Optional viewer errors never escape into teleop.
    observer.close()


def test_required_observer_surfaces_failure_only_when_checked(tmp_path):
    config_path = tmp_path / "robot.yaml"
    config_path.write_text(
        "name: rp1\nmjcf_path: rp1.xml\njoint_names: [hip]\nbody_names: [base]\n",
        encoding="utf-8",
    )
    config = load_robot_visualization_config(config_path)
    observer = AsyncMjviserObserver(
        config,
        backend_factory=lambda _: (_ for _ in ()).throw(RuntimeError("viewer failed")),
        required=True,
    )
    observer.start()
    deadline = time.monotonic() + 1.0
    while observer.error is None and time.monotonic() < deadline:
        time.sleep(0.005)
    with pytest.raises(RuntimeError, match="required mjviser"):
        observer.raise_if_failed()
    observer.close()


def test_mjviser_uses_a_fixed_world_origin_and_preserves_robot_world_qpos(
    monkeypatch, tmp_path
):
    """The viewer must not recenter the whole MuJoCo scene around the robot root."""

    class FakeModel:
        nq = 8
        njnt = 2
        nu = 0
        jnt_qposadr = np.asarray((0, 7), dtype=np.int32)
        qpos0 = np.asarray((0.0, 0.0, 0.78, 1.0, 0.0, 0.0, 0.0, 0.0))

        @classmethod
        def from_xml_path(cls, _path):
            return cls()

    class FakeData:
        def __init__(self, model):
            self.qpos = np.zeros(model.nq)
            self.qvel = np.zeros(7)
            self.ctrl = np.zeros(0)
            self.xpos = np.zeros((3, 3))
            self.xmat = np.tile(np.eye(3).reshape(1, 9), (3, 1))

    object_kind = SimpleNamespace(mjOBJ_BODY=1, mjOBJ_JOINT=2)

    def mj_name2id(_model, kind, name):
        if kind == object_kind.mjOBJ_BODY:
            return {"base": 1, "foot": 2}.get(name, -1)
        raise AssertionError("mj_name2id is only expected for bodies")

    def mj_id2name(_model, kind, index):
        assert kind == object_kind.mjOBJ_JOINT
        return {0: "root", 1: "hip"}.get(index)

    def mj_forward(_model, data):
        root = data.qpos[:3]
        data.xpos[0] = (0.0, 0.0, 0.0)
        data.xpos[1] = root
        data.xpos[2] = (root[0], root[1], root[2] - 0.78)

    fake_mujoco = SimpleNamespace(
        MjModel=FakeModel,
        MjData=FakeData,
        mjtObj=object_kind,
        mj_name2id=mj_name2id,
        mj_id2name=mj_id2name,
        mj_forward=mj_forward,
    )

    class FakeSceneApi:
        def __init__(self):
            self.grids = []
            self.frames = []

        def add_grid(self, name, **kwargs):
            self.grids.append((name, kwargs))
            return SimpleNamespace()

        def add_frame(self, name, **kwargs):
            self.frames.append((name, kwargs))
            return SimpleNamespace()

        def add_point_cloud(self, _name, **_kwargs):
            return SimpleNamespace()

    class FakeGui:
        def add_markdown(self, content):
            return SimpleNamespace(content=content)

    servers = []

    class FakeServer:
        def __init__(self, **_kwargs):
            self.scene = FakeSceneApi()
            self.gui = FakeGui()
            servers.append(self)

        def stop(self):
            pass

    scenes = []

    class FakeMujocoScene:
        def __init__(self, _server, _model, num_envs):
            assert num_envs == 1
            self._tracked_body_id = None
            # Match mjviser's actual default, which caused the regression.
            self.camera_tracking_enabled = True
            self.camera_tracking_at_gui_creation = None
            self.updates = []
            scenes.append(self)

        def create_visualization_gui(self, **_kwargs):
            self.camera_tracking_at_gui_creation = self.camera_tracking_enabled

        def update_from_arrays(self, **arrays):
            self.updates.append(
                {
                    key: None if value is None else np.asarray(value).copy()
                    for key, value in arrays.items()
                }
            )

    monkeypatch.setitem(sys.modules, "mujoco", fake_mujoco)
    monkeypatch.setitem(sys.modules, "viser", SimpleNamespace(ViserServer=FakeServer))
    monkeypatch.setitem(
        sys.modules, "mjviser", SimpleNamespace(ViserMujocoScene=FakeMujocoScene)
    )

    config = RobotVisualizationConfig(
        name="rp1-test",
        mjcf_path=tmp_path / "rp1.xml",
        joint_names=("hip",),
        body_names=("base", "foot"),
        tracked_body_name="base",
    )
    backend = MjviserBackend(config)

    scene = scenes[0]
    server_scene = servers[0].scene
    assert backend._configured_camera_target_id == 1
    assert scene._tracked_body_id is None
    assert scene.camera_tracking_enabled is False
    assert scene.camera_tracking_at_gui_creation is False

    assert len(server_scene.grids) == 1
    grid_name, grid_options = server_scene.grids[0]
    assert grid_name == "/world/grid"
    assert grid_options["plane"] == "xy"
    assert tuple(grid_options["position"]) == (0.0, 0.0, 0.0)

    assert len(server_scene.frames) == 1
    origin_name, origin_options = server_scene.frames[0]
    assert origin_name == "/world/origin"
    assert tuple(origin_options["position"]) == (0.0, 0.0, 0.0)

    world_qpos = np.asarray((2.0, -1.0, 0.78, 1.0, 0.0, 0.0, 0.0, 0.3))
    backend._update_robot_scene(world_qpos)
    update = scene.updates[-1]
    np.testing.assert_allclose(update["qpos"][0], world_qpos)
    np.testing.assert_allclose(update["body_xpos"][0, 1], (2.0, -1.0, 0.78))
    np.testing.assert_allclose(update["body_xpos"][0, 2], (2.0, -1.0, 0.0))
    np.testing.assert_allclose(world_qpos, (2.0, -1.0, 0.78, 1.0, 0.0, 0.0, 0.0, 0.3))

    raised_qpos = world_qpos.copy()
    raised_qpos[2] = 1.03
    backend._update_robot_scene(raised_qpos)
    raised_update = scene.updates[-1]
    np.testing.assert_allclose(raised_update["qpos"][0, 2], 1.03)
    np.testing.assert_allclose(raised_update["body_xpos"][0, 1, 2], 1.03)
    np.testing.assert_allclose(raised_update["body_xpos"][0, 2, 2], 0.25)
