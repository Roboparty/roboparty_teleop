from functools import partial
from pathlib import Path

import pytest

from roboparty_teleop.config import TeleopConfig, TeleopValidationError, load_config
from roboparty_teleop.contract import (
    BODY_JOINT_NAMES,
    HAND_JOINT_NAMES,
    BodyState,
    ControllerState,
    HandState,
    PoseState,
    TeleopFrame,
)
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.pico_topics_names import TOPICS
from roboparty_teleop.runner import UnifiedTeleopRunner, build_processors
from roboparty_teleop.runtime import TeleopPipeline
from roboparty_teleop.selector import FrameSelector
from roboparty_teleop.sources import SourceFrame
from roboparty_teleop.visualization import PicoViserBackend, VisualizationSnapshot
from roboparty_teleop.visualization.mjviser import AsyncMjviserObserver


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GMR_ASSETS = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
}


def _pose(position, *, timestamp_ns: int = 1) -> PoseState:
    return PoseState(position, (1.0, 0.0, 0.0, 0.0), timestamp_ns=timestamp_ns)


def _pico_frame() -> TeleopFrame:
    body = BodyState(tuple(_pose((float(index), 0.0, 1.0), timestamp_ns=4) for index in range(24)), 4)
    hand = HandState(tuple(_pose((0.01 * index, 0.2, 1.0), timestamp_ns=4) for index in range(26)), True, 4)
    controller = ControllerState(pose=_pose((0.3, 0.0, 1.1), timestamp_ns=4), primary=True)
    return TeleopFrame(
        timestamp_ns=4,
        body=body,
        hands={"left": hand},
        controllers={"right": controller},
        sequence=2,
    )


def test_retarget_false_loads_teleop_pico_contract():
    config = load_config(PROJECT_ROOT / "configs/teleop_pico.yaml")
    assert config.retarget is False
    assert config.processors == ()
    assert config.visualization.get("robot_config") in {None, ""}
    assert "robot_config" not in config.visualization
    assert config.pico_topics["topics"]["body_poses"] == TOPICS["body_poses"]


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"visualization": {"enabled": True, "layers": {"scaled_body": True}}}, "retarget"),
        ({"visualization": {"enabled": True, "layers": {"robot_reference": True, "pico_body": False, "pico_hands": False}}}, "robot_reference"),
        (
            {
                "visualization": {
                    "enabled": True,
                    "robot_config": "/tmp/rp1.yaml",
                    "layers": {"pico_body": True, "pico_hands": False, "pico_controllers": False},
                }
            },
            "robot_config",
        ),
        ({"outputs": ({"type": "sim2real_zmq", "processor": "rp1_gmr", "endpoint": "tcp://*:1"},)}, "retarget outputs"),
        (
            {
                "supervision": {"enabled": True, "delayed_after_ms": 100, "stale_after_ms": 150},
                "command_gate": "always",
            },
            "supervision",
        ),
        ({"processors": ("rp1_gmr",), "processor_options": {"rp1_gmr": dict(GMR_ASSETS)}}, "body processor"),
    ],
)
def test_retarget_false_rejects_retarget_dependencies(overrides, match):
    values = {
        "processors": (),
        "outputs": (),
        "components": ("body", "controllers", "hands"),
        "retarget": False,
        "visualization": {
            "enabled": True,
            "layers": {
                "pico_body": True,
                "pico_hands": True,
                "pico_controllers": True,
                "scaled_body": False,
                "robot_reference": False,
            },
        },
    }
    values.update(overrides)
    with pytest.raises(TeleopValidationError, match=match):
        TeleopConfig(**values)


def test_pico_only_snapshot_allows_empty_robot_fields():
    snapshot = VisualizationSnapshot.from_pico_frame(_pico_frame(), armed=True)
    assert snapshot.robot_qpos == ()
    assert snapshot.robot_body_names == ()
    assert len(snapshot.normalized_body) == len(BODY_JOINT_NAMES)
    assert set(snapshot.hands["left"]) == set(HAND_JOINT_NAMES)
    assert "right" in snapshot.controllers
    assert snapshot.armed is True


def test_pipeline_submits_pico_snapshot_without_processors():
    class Observer:
        def __init__(self):
            self.items = []

        def submit(self, item):
            self.items.append(item)

        def raise_if_failed(self):
            return None

    observer = Observer()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "hands", "controllers"}),
        [],
        [],
        observers=[observer],
        frame_snapshot_factory=VisualizationSnapshot.from_pico_frame,
    )
    pipeline.handle_source_frame(
        SourceFrame(
            timestamp_ns=4,
            body_timestamp_ns=4,
            body=[[float(index), 0.0, 1.0, 0.0, 0.0, 0.0, 1.0] for index in range(24)],
            hands={
                "left": {
                    "is_active": True,
                    "tracking_state": [
                        [0.01 * index, 0.2, 1.0, 0.0, 0.0, 0.0, 1.0] for index in range(26)
                    ],
                }
            },
            controllers={"right": {"pose": [0.3, 0.0, 1.1, 0.0, 0.0, 0.0, 1.0]}},
            component_timestamps={"body": 4, "hands": 4, "controllers": 4},
        )
    )
    assert len(observer.items) == 1
    assert isinstance(observer.items[0], VisualizationSnapshot)
    assert observer.items[0].robot_qpos == ()
    assert observer.items[0].hands


def test_retarget_true_pico_only_layers_does_not_load_robot_or_force_fk(monkeypatch):
    loaded = []

    def fake_load(path):
        loaded.append(path)
        raise AssertionError("robot visualization YAML must not be loaded")

    monkeypatch.setattr(
        "roboparty_teleop.visualization.load_robot_visualization_config",
        fake_load,
    )
    config = TeleopConfig(
        processors=("rp1_gmr",),
        processor_options={"rp1_gmr": dict(GMR_ASSETS)},
        components=("body", "hands"),
        visualization={
            "enabled": True,
            "robot_config": "/tmp/should-not-load.yaml",
            "layers": {
                "pico_body": True,
                "pico_hands": True,
                "pico_controllers": False,
                "scaled_body": False,
                "robot_reference": False,
            },
        },
    )
    runner = UnifiedTeleopRunner(config)
    assert loaded == []
    assert runner._processors[0]._capture_visualization is False
    assert runner._processors[0]._reference_builder is None
    assert runner.pipeline.frame_snapshot_factory is not None
    pico_snapshot = runner.pipeline.frame_snapshot_factory(_pico_frame())
    assert pico_snapshot.robot_qpos == ()
    assert len(runner._observers) == 1
    observer = runner._observers[0]
    assert isinstance(observer, AsyncMjviserObserver)
    assert isinstance(observer.backend_factory, partial)
    assert observer.backend_factory.func is PicoViserBackend
    assert observer.backend_factory.keywords == {"keyboard": runner._keyboard}


def test_build_processors_fk_stays_opt_in_when_visualization_config_present():
    config = TeleopConfig(
        processors=("rp1_gmr",),
        processor_options={"rp1_gmr": {**GMR_ASSETS, "build_fk_reference": False, "joint_count": 24}},
        components=("body",),
    )
    processors = build_processors(config, capture_visualization=True)
    assert processors[0]._capture_visualization is True
    assert processors[0]._reference_builder is None


def test_omitted_retarget_follows_body_processor():
    assert TeleopConfig(processors=(), components=("body",)).retarget is False
    assert TeleopConfig(
        processors=("rp1_gmr",),
        processor_options={"rp1_gmr": dict(GMR_ASSETS)},
        components=("body",),
    ).retarget is True
