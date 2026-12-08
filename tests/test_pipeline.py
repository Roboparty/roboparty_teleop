import time

import pytest

from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.arm_targets import CalibratedArmTargetMapper
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.processors import (
    GMRBodyRetargeter,
    ProcessorFrameError,
    RP1BodyProcessor,
    RP1GMRProcessor,
    RobopartyArmIKProcessor,
)
from roboparty_teleop.runtime import FreshnessWatchdog, HealthState, TeleopPipeline
from roboparty_teleop.selector import FrameSelector
from roboparty_teleop.sinks import Sink
from roboparty_teleop.sources import SourceFrame


def raw_pose(x=0.0, y=0.0, z=0.0):
    return [x, y, z, 0.0, 0.0, 0.0, 1.0]


def full_frame():
    return SourceFrame(
        timestamp_ns=100,
        body_timestamp_ns=100,
        body=[raw_pose() for _ in BODY_JOINT_NAMES],
        velocities=[[0.0] * 6 for _ in BODY_JOINT_NAMES],
        accelerations=[[0.0] * 6 for _ in BODY_JOINT_NAMES],
        imu_timestamps=[100] * len(BODY_JOINT_NAMES),
        controllers={"left": {"pose": raw_pose(-0.2, 1.0, 0.3)}, "right": {"pose": raw_pose(0.2, 1.0, 0.3)}},
        component_timestamps={"body": 100, "controllers": 100},
    )


def test_normalizer_produces_named_body_and_wrist_components():
    frame = XRobotFrameNormalizer().normalize(full_frame())
    assert frame.body.to_named_pose_dict().keys() == set(BODY_JOINT_NAMES)
    assert {"body", "left_wrist", "right_wrist"} <= frame.available_components
    assert frame.body.pose("Pelvis").frame_id == "xrobot_right_handed"
    assert frame.body.velocities[0] == (0.0, -0.0, 0.0, 0.0, -0.0, 0.0)


def test_normalizer_includes_motion_trackers():
    raw = full_frame()
    raw = SourceFrame(**{**raw.__dict__, "motion_trackers": {"tracker-1": {"pose": raw_pose(1, 2, 3), "velocity": [1,2,3,4,5,6], "acceleration": [0]*6, "timestamp_ns": 101}}})
    frame = XRobotFrameNormalizer().normalize(raw)
    assert "motion_trackers" in frame.available_components
    assert frame.motion_trackers["tracker-1"].pose.position == (1.0, -3.0, 2.0)


def test_normalizer_tracks_body_content_when_sdk_timestamps_are_zero():
    normalizer = XRobotFrameNormalizer()
    first = full_frame()
    first = SourceFrame(**{
        **first.__dict__,
        "body_timestamp_ns": 0,
        "imu_timestamps": [0] * len(BODY_JOINT_NAMES),
        "component_timestamps": {"body": 0},
    })
    second_body = [list(pose) for pose in first.body]
    second_body[0][0] = 0.1
    second = SourceFrame(**{**first.__dict__, "body": second_body})

    first_frame = normalizer.normalize(first)
    second_frame = normalizer.normalize(second)

    assert first_frame.body.timestamp_ns > 0
    assert second_frame.body.timestamp_ns > first_frame.body.timestamp_ns


def test_gmr_adapter_with_injected_retargeter():
    class Retargeter:
        def retarget(self, poses):
            assert "Pelvis" in poses
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24

    frame = XRobotFrameNormalizer().normalize(full_frame())
    result = RP1GMRProcessor(Retargeter()).process(frame)
    assert result.processor == "rp1_gmr"
    assert len(result.joint_position) == 24


def test_pipeline_reports_solver_timing_even_on_failure_and_excludes_fk(monkeypatch):
    from types import SimpleNamespace

    now_ns = [0]
    monkeypatch.setattr("roboparty_teleop.processors.gmr.time.perf_counter_ns", lambda: now_ns[0])
    fail = [False]

    class Solver:
        def retarget(self, _poses):
            now_ns[0] += 12_500_000
            if fail[0]:
                raise ValueError("solver failure")
            return [0, 0, 0, 1, 0, 0, 0] + [0] * 24

    def fk(_qpos, _frame):
        now_ns[0] += 80_000_000
        return {}

    durations = []
    processor = RP1GMRProcessor(Solver(), reference_builder=fk)
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(), FrameSelector({"body"}), [processor], [],
        observers=[SimpleNamespace(on_gmr_timing=durations.append)],
    )
    assert pipeline.handle_source_frame(full_frame(), changed_components={"body"})
    assert durations == [12.5]
    fail[0] = True
    assert pipeline.handle_source_frame(full_frame(), changed_components={"body"}) == []
    assert durations == [12.5, 12.5]

    def bad_alignment(_poses):
        raise ValueError("alignment failure")

    monkeypatch.setattr(processor._body_aligner, "process", bad_alignment)
    assert pipeline.handle_source_frame(full_frame(), changed_components={"body"}) == []
    # A frame which never calls GMR must not repeat the preceding solve time.
    assert durations == [12.5, 12.5]


def test_gmr_splits_floating_base_qpos_for_rp1_protocol():
    class Retargeter:
        def retarget(self, poses): return [1, 2, 3, 1, 0, 0, 0] + [0.1] * 24
    result = RP1GMRProcessor(Retargeter()).process(XRobotFrameNormalizer().normalize(full_frame()))
    assert list(result.root_position) == [1, 2, 3]
    assert list(result.root_orientation) == [1, 0, 0, 0]
    assert len(result.joint_position) == 24


def test_arm_ik_rejects_unmapped_xrobot_wrist_targets():
    frame = XRobotFrameNormalizer().normalize(full_frame())
    with pytest.raises(ValueError, match="robot_waist"):
        RobopartyArmIKProcessor(solver=object()).process(frame)


def test_arm_ik_accepts_explicit_target_mapper():
    class Solver:
        def solve_ik(self, left, right):
            return [1.0] * 10, [0.0] * 10

    mapper = lambda frame: (frame.left_wrist.pose, frame.right_wrist.pose)
    result = RobopartyArmIKProcessor(Solver(), target_mapper=mapper).process(XRobotFrameNormalizer().normalize(full_frame()))
    assert len(result.joint_position) == 10
    assert result.velocity == [0.0] * 10
    assert result.joint_position[4] == 0.0 and result.joint_position[9] == 0.0


def test_arm_mapper_uses_explicit_wrist_source():
    raw = full_frame()
    raw = SourceFrame(**{
        **raw.__dict__,
        "hands": {
            side: {"is_active": True, "tracking_state": [raw_pose(9, 9, 9)] * 26}
            for side in ("left", "right")
        },
        "headset_pose": raw_pose(),
    })
    frame = XRobotFrameNormalizer().normalize(raw)
    controller_mapper = CalibratedArmTargetMapper([[1,0,0],[0,1,0],[0,0,1]], [0,0,0], False, wrist_source="controller")
    hand_mapper = CalibratedArmTargetMapper([[1,0,0],[0,1,0],[0,0,1]], [0,0,0], False, wrist_source="hand")
    controller_left, _ = controller_mapper(frame)
    hand_left, _ = hand_mapper(frame)
    assert controller_left[0, 3] != hand_left[0, 3]


def test_arm_processor_update_dependencies_follow_wrist_source_and_head():
    hand_mapper = CalibratedArmTargetMapper(
        [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        [0, 0, 0],
        True,
        wrist_source="hand",
    )
    hand_processor = RobopartyArmIKProcessor(
        solver=object(), target_mapper=hand_mapper
    )
    assert hand_processor.update_components == frozenset(
        {"hand:left", "hand:right", "head"}
    )

    controller_mapper = CalibratedArmTargetMapper(
        [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        [0, 0, 0],
        False,
        wrist_source="controller",
    )
    controller_processor = RobopartyArmIKProcessor(
        solver=object(), target_mapper=controller_mapper
    )
    assert controller_processor.update_components == frozenset(
        {"controller:left:pose", "controller:right:pose"}
    )


def test_pipeline_publishes_both_processor_results():
    class Retargeter:
        def retarget(self, poses): return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24
    class Solver:
        def solve_ik(self, left, right): return [0.0] * 10, [0.0] * 10
    class MemorySink(Sink):
        def __init__(self): super().__init__(); self.items = []
        def _open(self): pass
        def _publish(self, item): self.items.append(item)
    sink = MemorySink(); sink.open()
    processors = [RP1GMRProcessor(Retargeter()), RobopartyArmIKProcessor(Solver(), target_mapper=lambda f: (f.left_wrist.pose, f.right_wrist.pose))]
    pipeline = TeleopPipeline(XRobotFrameNormalizer(), FrameSelector({"body", "controllers"}), processors, [sink])
    results = pipeline.handle_source_frame(full_frame())
    assert [result.processor for result in results] == ["rp1_gmr", "roboparty_arm_ik"]
    assert [item["processor"] for item in sink.items] == ["rp1_gmr", "roboparty_arm_ik"]


def test_pipeline_notifies_selected_frame_before_gmr():
    order = []

    class Retargeter:
        def retarget(self, poses):
            order.append("gmr")
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24

    class Observer:
        def on_selected_frame(self, frame):
            order.append(("frame", frame.body is not None))

        def submit(self, item):
            order.append(("submit", item))

        def raise_if_failed(self):
            pass

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            return "snap"

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [Processor(Retargeter())],
        [],
        observers=[Observer()],
    )
    pipeline.handle_source_frame(full_frame())
    assert order[0] == ("frame", True)
    assert order[1] == "gmr"
    assert order[2] == ("submit", "snap")


def test_visualization_observer_receives_reference_while_disarmed():
    class Retargeter:
        def retarget(self, poses):
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            return (frame.sequence_id, reference.processor, armed)

    class Observer:
        def __init__(self): self.items = []
        def submit(self, item): self.items.append(item)
        def raise_if_failed(self): pass

    observer = Observer()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(), FrameSelector({"body"}),
        [Processor(Retargeter())], [], command_gate="controller", observers=[observer],
    )
    pipeline.handle_source_frame(full_frame())
    assert observer.items == [(1, "rp1_gmr", False)]


def test_controller_command_gate_starts_disarmed_and_a_b_toggle_output():
    class Retargeter:
        def retarget(self, poses):
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24
    class MemorySink(Sink):
        def __init__(self): super().__init__(); self.items = []
        def _open(self): pass
        def _publish(self, item): self.items.append(item)

    sink = MemorySink(); sink.open()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(), FrameSelector({"body", "controllers"}),
        [RP1GMRProcessor(Retargeter())], [sink], command_gate="controller",
    )
    base = full_frame()
    pipeline.handle_source_frame(base)
    assert sink.items == []
    armed = SourceFrame(**{**base.__dict__, "timestamp_ns": 101, "controllers": {**base.controllers, "right": {"pose": raw_pose(), "primary_button": True}}})
    pipeline.handle_source_frame(armed)
    assert len(sink.items) == 1
    disarmed = SourceFrame(**{**base.__dict__, "timestamp_ns": 102, "controllers": {**base.controllers, "right": {"pose": raw_pose(), "secondary_button": True}}})
    pipeline.handle_source_frame(disarmed)
    assert len(sink.items) == 1


def test_watchdog_states():
    watchdog = FreshnessWatchdog(1.0)
    assert watchdog.state is HealthState.STARTING
    watchdog.observe()
    assert watchdog.state is HealthState.ACTIVE
    time.sleep(0.003)
    assert watchdog.state is HealthState.STALE


def test_processor_component_freshness_rejects_frozen_body():
    class Retargeter:
        def retarget(self, poses):
            return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(), FrameSelector({"body"}),
        [RP1GMRProcessor(Retargeter())], [], freshness_timeout_ms=1.0,
    )
    first = full_frame()
    pipeline.handle_source_frame(first)
    time.sleep(0.003)
    newer_tracking_same_body = SourceFrame(**{
        **first.__dict__, "timestamp_ns": 200,
        "component_timestamps": {"body": 100, "controllers": 200},
    })
    with pytest.raises(RuntimeError, match="body became stale"):
        pipeline.handle_source_frame(newer_tracking_same_body)


class RuntimeErrorObserver:
    def __init__(self):
        self.events = []
        self.health_errors = []
        self.snapshots = []

    def on_worker_runtime_error(self, event):
        self.events.append(event)

    def set_health_error(self, message):
        self.health_errors.append(message)

    def submit(self, snapshot):
        self.snapshots.append(snapshot)

    def raise_if_failed(self):
        return None


def _valid_qpos():
    return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] + [0.0] * 24


def test_pipeline_reports_bad_gmr_frame_and_processes_next_frame(capsys):
    class Retargeter:
        def __init__(self):
            self.calls = 0

        def retarget(self, poses):
            self.calls += 1
            if self.calls == 1:
                raise ValueError("transient solver failure")
            return _valid_qpos()

    observer = RuntimeErrorObserver()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [RP1GMRProcessor(Retargeter())],
        [],
        observers=[observer],
    )

    assert pipeline.handle_source_frame(full_frame()) == []
    event = pipeline.last_worker_runtime_errors[0]
    assert event == observer.events[0]
    assert event["type"] == "worker_runtime_error"
    assert event["processor"] == "rp1_gmr"
    assert event["stage"] == "gmr"
    assert event["sequence_id"] == 1
    assert event["source_timestamp_ns"] == 100
    assert event["error"] == "ValueError: transient solver failure"
    assert '"type": "worker_runtime_error"' in capsys.readouterr().err

    references = pipeline.handle_source_frame(full_frame())
    assert len(references) == 1
    assert references[0].processor == "rp1_gmr"
    assert pipeline.last_worker_runtime_errors == ()


def test_failed_processor_does_not_block_another_processor(capsys):
    class BrokenRetargeter:
        def retarget(self, poses):
            raise RuntimeError("broken")

    class WorkingRetargeter:
        def retarget(self, poses):
            return _valid_qpos()

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [
            RP1GMRProcessor(BrokenRetargeter(), name="broken_gmr"),
            RP1GMRProcessor(WorkingRetargeter(), name="working_gmr"),
        ],
        [],
    )

    references = pipeline.handle_source_frame(full_frame())
    assert [reference.processor for reference in references] == ["working_gmr"]
    assert pipeline.last_worker_runtime_errors[0]["processor"] == "broken_gmr"
    capsys.readouterr()


def test_continuous_processor_failures_reset_continuity_once(capsys):
    class Backend:
        def __init__(self):
            self.fail = False
            self.tracking_lost_calls = 0

        def retarget(self, poses):
            if self.fail:
                raise RuntimeError("solver unavailable")
            return _valid_qpos()

        def on_tracking_lost(self):
            self.tracking_lost_calls += 1

    def frame_at(timestamp):
        frame = full_frame()
        return SourceFrame(
            **{
                **frame.__dict__,
                "timestamp_ns": timestamp,
                "body_timestamp_ns": timestamp,
                "imu_timestamps": [timestamp] * len(BODY_JOINT_NAMES),
                "component_timestamps": {"body": timestamp},
            }
        )

    now = [0.0]
    backend = Backend()
    processor = RP1BodyProcessor(backend, height_strategy="none")
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [processor],
        [],
        freshness_timeout_ms=200.0,
        clock=lambda: now[0],
    )

    assert len(pipeline.handle_source_frame(frame_at(100))) == 1
    backend.fail = True
    now[0] = 0.05
    assert pipeline.handle_source_frame(frame_at(101)) == []
    assert backend.tracking_lost_calls == 0
    now[0] = 0.21
    assert pipeline.handle_source_frame(frame_at(102)) == []
    assert backend.tracking_lost_calls == 1
    now[0] = 0.40
    assert pipeline.handle_source_frame(frame_at(103)) == []
    assert backend.tracking_lost_calls == 1

    backend.fail = False
    now[0] = 0.41
    assert len(pipeline.handle_source_frame(frame_at(104))) == 1
    capsys.readouterr()


def test_successful_recovery_resets_continuity_after_failure_timeout(capsys):
    class Backend:
        def __init__(self):
            self.fail = False
            self.tracking_lost_calls = 0

        def retarget(self, poses):
            if self.fail:
                raise RuntimeError("solver unavailable")
            return _valid_qpos()

        def on_tracking_lost(self):
            self.tracking_lost_calls += 1

    def frame_at(timestamp):
        frame = full_frame()
        return SourceFrame(
            **{
                **frame.__dict__,
                "timestamp_ns": timestamp,
                "body_timestamp_ns": timestamp,
                "imu_timestamps": [timestamp] * len(BODY_JOINT_NAMES),
                "component_timestamps": {"body": timestamp},
            }
        )

    now = [0.0]
    backend = Backend()
    processor = RP1BodyProcessor(backend, height_strategy="none")
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [processor],
        [],
        freshness_timeout_ms=200.0,
        clock=lambda: now[0],
    )

    assert len(pipeline.handle_source_frame(frame_at(100))) == 1
    backend.fail = True
    now[0] = 0.05
    assert pipeline.handle_source_frame(frame_at(101)) == []
    now[0] = 0.19
    assert pipeline.handle_source_frame(frame_at(102)) == []
    assert backend.tracking_lost_calls == 0

    backend.fail = False
    now[0] = 0.21
    assert len(pipeline.handle_source_frame(frame_at(103))) == 1
    assert backend.tracking_lost_calls == 1

    # A later failure window can trigger one new continuity reset.
    backend.fail = True
    now[0] = 0.25
    assert pipeline.handle_source_frame(frame_at(104)) == []
    now[0] = 0.46
    assert pipeline.handle_source_frame(frame_at(105)) == []
    assert backend.tracking_lost_calls == 2
    capsys.readouterr()


def test_pipeline_reports_bad_fk_frame_and_retries_next_frame(capsys):
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class ReferenceBuilder:
        def __init__(self):
            self.calls = 0

        def __call__(self, qpos, frame):
            self.calls += 1
            if self.calls == 1:
                raise ValueError("transient FK failure")
            return {}

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [
            RP1GMRProcessor(
                Retargeter(), reference_builder=ReferenceBuilder()
            )
        ],
        [],
    )

    assert pipeline.handle_source_frame(full_frame()) == []
    assert pipeline.last_worker_runtime_errors[0]["stage"] == "fk"
    assert len(pipeline.handle_source_frame(full_frame())) == 1
    capsys.readouterr()


def test_optional_producer_visualization_failure_keeps_reference(capsys):
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    observer = RuntimeErrorObserver()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [
            RP1GMRProcessor(
                Retargeter(),
                capture_visualization=True,
                visualization_required=False,
            )
        ],
        [],
        observers=[observer],
        visualization_required=False,
    )

    references = pipeline.handle_source_frame(full_frame())
    assert len(references) == 1
    assert "visualization" not in references[0].metadata
    assert pipeline.last_worker_runtime_errors[0]["stage"] == "producer_visualization"
    assert observer.snapshots == []
    capsys.readouterr()


def test_optional_snapshot_failure_keeps_reference_and_output(capsys):
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            raise ValueError("bad snapshot")

    class MemorySink(Sink):
        def __init__(self):
            super().__init__()
            self.items = []

        def _open(self):
            return None

        def _publish(self, item):
            self.items.append(item)

    sink = MemorySink()
    sink.open()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [Processor(Retargeter())],
        [sink],
        visualization_required=False,
    )

    references = pipeline.handle_source_frame(full_frame())
    assert len(references) == len(sink.items) == 1
    assert pipeline.last_worker_runtime_errors[0]["stage"] == "processor_visualization"
    capsys.readouterr()


def test_optional_observer_submit_failure_keeps_reference_and_output(capsys):
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            return "snapshot"

    class OptionalObserver:
        required = False

        def submit(self, snapshot):
            raise TypeError("unsupported snapshot")

        def raise_if_failed(self):
            return None

    class MemorySink(Sink):
        def __init__(self):
            super().__init__()
            self.items = []

        def _open(self):
            return None

        def _publish(self, item):
            self.items.append(item)

    sink = MemorySink()
    sink.open()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [Processor(Retargeter())],
        [sink],
        observers=[OptionalObserver()],
    )

    references = pipeline.handle_source_frame(full_frame())
    assert len(references) == len(sink.items) == 1
    assert pipeline.last_worker_runtime_errors[0]["stage"] == "observer_visualization"
    capsys.readouterr()


def test_raw_viewer_snapshot_does_not_clear_same_frame_gmr_error(capsys):
    class Retargeter:
        def retarget(self, poses):
            raise ValueError("GMR failed")

    class Observer:
        required = False

        def __init__(self):
            self.health_error = None
            self.snapshots = []

        def set_health_error(self, message):
            self.health_error = message

        def submit(self, snapshot):
            self.snapshots.append(snapshot)
            self.health_error = None

        def raise_if_failed(self):
            return None

    observer = Observer()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [RP1GMRProcessor(Retargeter())],
        [],
        observers=[observer],
        frame_snapshot_factory=lambda frame, armed=False: "raw-pico-snapshot",
    )

    assert pipeline.handle_source_frame(full_frame()) == []
    assert observer.snapshots == ["raw-pico-snapshot"]
    assert observer.health_error == "rp1_gmr gmr: ValueError: GMR failed"
    capsys.readouterr()


def test_required_observer_submit_failure_remains_fatal():
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            return "snapshot"

    class RequiredObserver:
        required = True

        def submit(self, snapshot):
            raise TypeError("required observer rejected snapshot")

        def raise_if_failed(self):
            return None

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [Processor(Retargeter())],
        [],
        observers=[RequiredObserver()],
    )

    with pytest.raises(TypeError, match="required observer rejected snapshot"):
        pipeline.handle_source_frame(full_frame())


def test_required_snapshot_failure_remains_fatal():
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class Processor(RP1GMRProcessor):
        def visualization_snapshot(self, frame, reference, *, armed=False):
            raise ValueError("required snapshot failed")

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [Processor(Retargeter())],
        [],
        visualization_required=True,
    )

    with pytest.raises(ValueError, match="required snapshot failed"):
        pipeline.handle_source_frame(full_frame())


def test_frame_snapshot_factory_failure_is_recoverable_when_optional(capsys):
    calls = 0

    def snapshot_factory(frame, *, armed=False):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("bad frame snapshot")
        return None

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [],
        [],
        frame_snapshot_factory=snapshot_factory,
        visualization_required=False,
    )

    assert pipeline.handle_source_frame(full_frame()) == []
    assert pipeline.last_worker_runtime_errors[0]["stage"] == "frame_visualization"
    assert pipeline.handle_source_frame(full_frame()) == []
    assert pipeline.last_worker_runtime_errors == ()
    capsys.readouterr()


def test_pipeline_does_not_catch_keyboard_interrupt():
    class Retargeter:
        def retarget(self, poses):
            raise KeyboardInterrupt

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [RP1GMRProcessor(Retargeter())],
        [],
    )

    with pytest.raises(KeyboardInterrupt):
        pipeline.handle_source_frame(full_frame())


def test_gmr_factory_initialization_error_remains_fatal():
    def factory():
        raise RuntimeError("bad GMR configuration")

    backend = GMRBodyRetargeter(factory=factory)
    with pytest.raises(RuntimeError, match="bad GMR configuration"):
        backend.start()


def test_sink_failure_remains_fatal(capsys):
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    class BrokenSink(Sink):
        def _open(self):
            return None

        def _publish(self, item):
            raise RuntimeError("output transport failed")

    sink = BrokenSink()
    sink.open()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [RP1GMRProcessor(Retargeter())],
        [sink],
    )

    with pytest.raises(RuntimeError, match="output transport failed"):
        pipeline.handle_source_frame(full_frame())
    assert pipeline.last_worker_runtime_errors == ()
    assert capsys.readouterr().err == ""


def test_required_producer_visualization_failure_remains_fatal():
    class Retargeter:
        def retarget(self, poses):
            return _valid_qpos()

    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [
            RP1GMRProcessor(
                Retargeter(),
                capture_visualization=True,
                visualization_required=True,
            )
        ],
        [],
        visualization_required=True,
    )

    with pytest.raises(ProcessorFrameError) as captured:
        pipeline.handle_source_frame(full_frame())
    assert captured.value.stage == "producer_visualization"
