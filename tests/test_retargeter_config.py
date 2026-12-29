import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from roboparty_teleop.config import (
    TeleopConfig,
    TeleopValidationError,
    inspect_yaml_body_retarget,
    load_config,
    resolve_retargeter,
)
from roboparty_teleop.runner import build_processors
from roboparty_teleop.processors import GMRBodyRetargeter, RP1BodyProcessor, SomaBodyRetargeter


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GMR_ASSETS = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
}


def _soma_options(**overrides):
    values = {
        "robot": "rp1",
        "calibration": "/tmp/retarget_calibration_pico.yaml",
        "python": "/tmp/hhtools/bin/python",
    }
    values.update(overrides)
    return values


def test_default_launch_yaml_stays_gmr(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    for path in (
        PROJECT_ROOT / "configs/teleop_ros2.yaml",
        PROJECT_ROOT / "configs/teleop_zmq.yaml",
    ):
        peeked = inspect_yaml_body_retarget(path)
        assert peeked["processor"] == "rp1_gmr"
        assert peeked["kind"] == "gmr"
        assert peeked["robot_xml"]
        assert peeked["ik_config"]
        config = load_config(path)
        assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "gmr"


def test_omitted_retargeter_defaults_to_gmr():
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": dict(GMR_ASSETS)})
    assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "gmr"


def test_rp1_body_alias_defaults_to_gmr():
    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": dict(GMR_ASSETS)})
    assert resolve_retargeter("rp1_body", config.processor_options["rp1_body"]) == "gmr"


def test_rp1_soma_alias_forces_soma():
    config = TeleopConfig(
        processors=("rp1_soma",),
        processor_options={"rp1_soma": {"soma": _soma_options()}},
    )
    assert resolve_retargeter("rp1_soma", config.processor_options["rp1_soma"]) == "soma"


def test_rp1_gmr_can_select_soma_backend():
    options = {"retargeter": "soma", "soma": _soma_options()}
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})
    assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "soma"


def test_rp1_soma_rejects_gmr_retargeter():
    with pytest.raises(TeleopValidationError, match="rp1_soma requires retargeter: soma"):
        TeleopConfig(
            processors=("rp1_soma",),
            processor_options={"rp1_soma": {"retargeter": "gmr", "soma": _soma_options()}},
        )


def test_missing_soma_fields_are_rejected():
    with pytest.raises(TeleopValidationError, match="soma.calibration"):
        TeleopConfig(
            processors=("rp1_gmr",),
            processor_options={
                "rp1_gmr": {
                    "retargeter": "soma",
                    "soma": {"robot": "rp1", "python": "/tmp/python"},
                }
            },
        )


def test_dual_body_processors_are_rejected():
    with pytest.raises(TeleopValidationError, match="only one RP1 body processor"):
        TeleopConfig(processors=("rp1_gmr", "rp1_soma"))


def test_supervision_accepts_rp1_soma_alias():
    config = TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_soma",),
        processor_options={"rp1_soma": {"soma": _soma_options()}},
        outputs=(
            {"type": "zmq", "processor": "rp1_soma", "endpoint": "tcp://127.0.0.1:28799"},
        ),
        supervision={"delayed_after_ms": 100, "stale_after_ms": 150},
    )
    assert config.supervision["enabled"] is True


def test_visualization_accepts_rp1_soma_alias():
    config = TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_soma",),
        processor_options={"rp1_soma": {"soma": _soma_options()}},
        visualization={"enabled": True, "robot_config": "/tmp/rp1.yaml"},
    )
    assert config.visualization["enabled"] is True


def test_unknown_retargeter_is_rejected():
    with pytest.raises(TeleopValidationError, match="gmr, soma, frax, pn_mink or none"):
        TeleopConfig(
            processors=("rp1_gmr",),
            processor_options={"rp1_gmr": {"retargeter": "official_soma"}},
        )


def test_build_processors_selects_soma_backend_without_starting_worker():
    config = TeleopConfig(
        processors=("rp1_gmr",),
        processor_options={
            "rp1_gmr": {
                "retargeter": "soma",
                "soma": _soma_options(),
                "align_pelvis_xy_yaw": False,
            }
        },
    )
    processors = build_processors(config)
    assert len(processors) == 1
    processor = processors[0]
    assert isinstance(processor, RP1BodyProcessor)
    assert processor.name == "rp1_gmr"
    assert isinstance(processor._backend, SomaBodyRetargeter)


def test_gmr_retargeter_requires_robot_xml_and_ik_config():
    with pytest.raises(TeleopValidationError, match="robot_xml"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {"ik_config": "/tmp/ik.json"}})
    with pytest.raises(TeleopValidationError, match="ik_config"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {"robot_xml": "/tmp/rp1.xml"}})
    with pytest.raises(TeleopValidationError, match="official GMR"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {}})


def test_build_processors_default_gmr_backend():
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": dict(GMR_ASSETS)})
    processors = build_processors(config)
    assert isinstance(processors[0]._backend, GMRBodyRetargeter)
    assert processors[0].name == "rp1_gmr"


UFO_RP1_OPTIONS = {
    "retargeter": "gmr",
    "max_iter": 5, "velocity_limit": 3 * 3.141592653589793,
    "robot_height_target": 0.04, "robot_height_bootstrap_frames": 10,
    "robot_xml": str(PROJECT_ROOT / "assets/robots/rp1_description/mjcf/robot_24dof.teleop.xml"),
    "ik_config": str(PROJECT_ROOT / "assets/gmr/xrobot_to_rp1_ufo.json"),
}


def test_ufo_rp1_backend_is_lazy_and_owns_alignment():
    options = dict(UFO_RP1_OPTIONS)
    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": options})
    processor = build_processors(config)[0]
    assert processor._backend._retargeter is None
    assert processor._body_aligner.align_pelvis_xy_yaw is False
    assert processor._body_aligner.height_strategy == "none"
    for extra in ({"align_pelvis_xy_yaw": True}, {"height_strategy": "bootstrap"}):
        with pytest.raises(TeleopValidationError, match="owns height alignment"):
            TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": {**options, **extra}})


def test_ufo_profile_selects_ufo_rp1_and_reference_interface(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_HUMAN_HEIGHT", "1.75")
    monkeypatch.setenv("UFO_BACKWARD_ONNX", "/models/backward_encoder.onnx")
    config = load_config(PROJECT_ROOT / "configs/teleop_ufo.yaml")
    assert config.source_mode == "callback"  # Generic polling env cannot bypass coherent sampling.
    assert config.processor_options["rp1_body"]["retargeter"] == "gmr"
    assert config.outputs[0]["type"] == "ros2_ufo_latent"
    assert config.supervision["controller_stop"] is False
    assert inspect_yaml_body_retarget(PROJECT_ROOT / "configs/teleop_ufo.yaml")["kind"] == "gmr"


@pytest.mark.parametrize("profile, missing_selected, expected_error", [
    ("teleop_ufo.yaml", None, None),
    ("teleop_ros2.yaml", None, "ik_config not found"),
    ("teleop_ufo.yaml", "ik_config", "ik_config not found"),
    ("teleop_ufo.yaml", "robot_xml", "robot_xml not found"),
])
def test_ros2_launcher_checks_selected_assets(tmp_path, profile, missing_selected, expected_error):
    # Run the real resource preflight, but never start the SDK or teleop runtime.
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "if sys.argv[1:3] == ['-m', 'roboparty_teleop']:\n"
        "    Path(os.environ['LAUNCH_ARGS']).write_text(json.dumps(sys.argv[1:]))\n"
        "elif sys.argv[1:2] != ['-c']:\n"
        "    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
    )
    python.chmod(0o755)
    missing = str(tmp_path / "missing")
    config = PROJECT_ROOT / "configs" / profile
    if missing_selected == "ik_config":
        selected = tmp_path / "selected.yaml"
        selected.write_text(config.read_text().replace(
            "${TELEOP_ASSETS}/gmr/xrobot_to_rp1_ufo.json", missing))
        config = selected
    launch_args = tmp_path / "launch.json"
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("")
    env = {
        **os.environ,
        "UNIFIED_TELEOP_PYTHON": str(python), "TELEOP_CONFIG": str(config),
        "ROS_SETUP": str(ros_setup),
        "LAUNCH_ARGS": str(launch_args), "TELEOP_ASSETS": str(PROJECT_ROOT / "assets"),
        "RP1_HUMAN_HEIGHT": "1.75", "XR_SOURCE_MODE": "polling",
        "RP1_ROBOT_XML": missing if missing_selected == "robot_xml" else UFO_RP1_OPTIONS["robot_xml"],
        "RP1_GMR_IK_CONFIG": missing,
        "RP1_VISUALIZATION_CONFIG": str(PROJECT_ROOT / "configs/robots/rp1_24dof.yaml"),
    }
    result = subprocess.run(["bash", "scripts/run_ros2.sh"], cwd=PROJECT_ROOT,
                            env=env, capture_output=True, text=True, timeout=20)
    if expected_error:
        assert result.returncode != 0
        assert expected_error in result.stderr
        assert not launch_args.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert json.loads(launch_args.read_text()) == [
            "-m", "roboparty_teleop", "--config", str(config), "--check-sdk", "--run"]


@pytest.mark.parametrize("present", [True, False])
def test_shared_ros_setup_supports_custom_installation(tmp_path, present):
    setup = tmp_path / "custom_ros.bash"
    if present:
        setup.write_text("export TELEOP_TEST_ROS=ready\n")
    result = subprocess.run(
        ["bash", "-uc", 'source "$1" required || exit $?; [[ "$TELEOP_TEST_ROS" == ready && "$-" == *u* ]]',
         "test", str(PROJECT_ROOT / "scripts/lib/source_ros.sh")],
        env={**os.environ, "ROS_SETUP": str(setup), "ROS_DISTRO": "unavailable"},
        capture_output=True, text=True, timeout=5,
    )
    if present:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert f"ROS 2 setup not found: {setup}" in result.stderr


def _ufo_rp1_poses():
    import numpy as np
    from roboparty_teleop.contract import BODY_JOINT_NAMES as XR_BODY_JOINT_NAMES
    positions = {
        "Pelvis": (0.0, 1.0, 0.0),
        "Left_Hip": (-0.12, 0.92, 0.0),
        "Right_Hip": (0.12, 0.92, 0.0),
        "Spine1": (0.0, 1.12, 0.0),
        "Spine2": (0.0, 1.28, 0.0),
        "Spine3": (0.0, 1.45, 0.0),
        "Left_Knee": (-0.12, 0.52, 0.02),
        "Right_Knee": (0.12, 0.52, 0.02),
        "Left_Ankle": (-0.12, 0.12, 0.0),
        "Right_Ankle": (0.12, 0.12, 0.0),
        "Left_Foot": (-0.12, 0.02, 0.12),
        "Right_Foot": (0.12, 0.02, 0.12),
        "Neck": (0.0, 1.62, 0.0),
        "Left_Collar": (-0.12, 1.52, 0.0),
        "Right_Collar": (0.12, 1.52, 0.0),
        "Head": (0.0, 1.78, 0.0),
        "Left_Shoulder": (-0.28, 1.50, 0.0),
        "Right_Shoulder": (0.28, 1.50, 0.0),
        "Left_Elbow": (-0.52, 1.18, 0.0),
        "Right_Elbow": (0.52, 1.18, 0.0),
        "Left_Wrist": (-0.62, 0.88, 0.0),
        "Right_Wrist": (0.62, 0.88, 0.0),
        "Left_Hand": (-0.66, 0.78, 0.0),
        "Right_Hand": (0.66, 0.78, 0.0),
    }
    poses = np.zeros((len(XR_BODY_JOINT_NAMES), 7), dtype=np.float32)
    for idx, name in enumerate(XR_BODY_JOINT_NAMES):
        poses[idx, :3] = positions[name]
        poses[idx, 3:7] = [0.0, 0.0, 0.0, 1.0]
    return poses


def test_ufo_rp1_matches_legacy_rp1_reference_and_keeps_viewer(monkeypatch):
    # Other integration tests install a fake GMR; use the actual solver for this golden.
    for name in list(sys.modules):
        if name == "general_motion_retargeting" or name.startswith("general_motion_retargeting."):
            monkeypatch.delitem(sys.modules, name)

    import numpy as np
    pytest.importorskip("mink")
    from roboparty_teleop.normalizer import XRobotFrameNormalizer
    from roboparty_teleop.sources import SourceFrame
    from roboparty_teleop.sinks import build_sim2real_motion_payload

    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": {
        **UFO_RP1_OPTIONS, "build_fk_reference": True}}, visualization={})
    processor = build_processors(config, capture_visualization=True)[0]
    normalizer = XRobotFrameNormalizer()
    for i in range(20):
        frame = normalizer.normalize(SourceFrame(timestamp_ns=i+1,
            body=_ufo_rp1_poses(), component_timestamps={"body": i+1}))
        ref = processor.process(frame)
        if i in LEGACY_RP1_QPOS:
            actual = np.r_[ref.root_position, ref.root_orientation, ref.joint_position]
            np.testing.assert_allclose(actual, LEGACY_RP1_QPOS[i], rtol=0, atol=1e-6)
        assert not processor.drain_runtime_errors()
        assert ref.metadata["visualization"]["schema_version"] == 1
        assert processor.visualization_snapshot(frame, ref) is not None
        assert ref.metadata["body_alignment"]["height_offset_m"] == 0
        payload = build_sim2real_motion_payload(ref)
        assert len(payload["joint_pos"]) == 24
        assert len(payload["body_pos_w"]) == 27
    backend = processor._backend
    baseline = backend._baseline_z
    processor.on_tracking_lost()
    assert backend._baseline_z == baseline


@pytest.mark.parametrize("field,value", [("actual_human_height", float("nan")),
    ("actual_human_height", 0), ("velocity_limit", -1), ("max_iter", -1)])
def test_ufo_rp1_rejects_invalid_robot_or_height(field, value):
    pytest.importorskip("mink")
    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": {**UFO_RP1_OPTIONS, field: value}})
    with pytest.raises(ValueError):
        build_processors(config)[0]._backend.start()


# Frozen outputs from the original UFO XRobotRetargetWorkerRuntime, 1.75 m neutral input.
LEGACY_RP1_QPOS = {
    0: [
        -0.07300382107, -0.07505198568, 0.7844280005, 0.8836861253, -0.01235778444, -0.1143793762,
        0.4537218213, 0.2377501875, -0.0369214341, -0.4222910404, -0.03964971751, -0.05873954296,
        0.05006298795, -0.04112526774, 0.1094629914, -0.414329946, 0.07214058191, 0.04206849635,
        0.0319837518, -0.3583000898, 0.4498871863, -0.5646119118, 0.1563782096, 0.5654866695,
        0.5654866695, -0.3302048147, 0.03437229618, -0.5654866695, -0.2228216082, 0.337610513,
        -0.2818498909,
    ],
    9: [
        -0.000458007009, -0.01199469343, 0.7822722793, 0.7326446176, 0.01181314047, -0.01578474417,
        0.6803257465, 0.206980899, -0.04170037434, -0.07599761337, 0.05734074116, -0.1060658395,
        0.03163330257, -0.1835113317, 0.0297574643, -0.08240237832, -0.05772304535, -0.07496070862,
        -0.03624613956, -0.06737606972, 0.04645889997, -1.490180016, -0.4699999988, 1.48447597,
        1.24000001, -0.1958593875, 0.2587992251, -1.481693745, -0.2918481231, 1.493920445,
        -0.01746727899,
    ],
    19: [
        -0.001214418677, -0.01515438221, 0.781914711, 0.7242370248, 0.004796280526, -0.006973937154,
        0.6894991994, 0.1739131063, -0.03909270093, -0.04934703186, 0.056859795, -0.09627325833,
        0.03275581077, -0.1583247334, 0.03182916343, -0.05548882857, -0.05711971596, -0.07518986613,
        -0.03635785729, -0.04713091999, 0.07063893974, -1.552391648, -0.4699999988, 1.494439602,
        1.24000001, -0.0910263136, 0.2837016582, -1.50494647, -0.299472183, 1.494669437,
        -0.005680609029,
    ],
}


def test_ufo_rp1_rejects_corrupt_input_before_updating_height():
    import copy
    import numpy as np
    pytest.importorskip("mink")
    from roboparty_teleop.normalizer import XRobotFrameNormalizer
    from roboparty_teleop.sources import SourceFrame
    from roboparty_teleop.processors.body_alignment import LiveBodyAligner
    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": UFO_RP1_OPTIONS})
    backend = build_processors(config)[0]._backend
    aligner = LiveBodyAligner(align_pelvis_xy_yaw=False, height_strategy="none")
    poses = XRobotFrameNormalizer().normalize(SourceFrame(timestamp_ns=1,
        body=_ufo_rp1_poses())).body.to_named_pose_dict()
    for bad in ([np.nan, 0, 0], [0, 0], [0, float("inf"), 0]):
        data = copy.deepcopy(poses)
        data["Pelvis"] = (bad, poses["Pelvis"][1])
        with pytest.raises(ValueError):
            backend.retarget(aligner.process(data).poses)
    data = copy.deepcopy(poses)
    data["Pelvis"] = (poses["Pelvis"][0], [0, 0, 0, 0])
    with pytest.raises(ValueError):
        backend.retarget(aligner.process(data).poses)
    assert backend._baseline_z is None and backend._retargeter is None
