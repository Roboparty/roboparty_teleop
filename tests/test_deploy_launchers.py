import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_CONFIG = str(PROJECT_ROOT / "configs/rp1_deploy/teleop_ros2_28dof.yaml")
UFO_CONFIG = str(PROJECT_ROOT / "configs/teleop_ufo.yaml")
UNSET = (
    "UNIFIED_TELEOP_PYTHON", "TELEOP_CONFIG", "RP1_DEPLOY_CONFIG", "FASTRTPS_DEFAULT_PROFILES_FILE",
    "RMW_FASTRTPS_USE_QOS_FROM_XML", "ROS_DOMAIN_ID", "ROS_LOCALHOST_ONLY", "RP1_HUMAN_HEIGHT",
    "UFO_BACKWARD_ONNX", "UFO_PICO_SERVICE", "UFO_CLOCK_SERVICE", "RP1_ROBOT_XML",
    "RP1_VISUALIZATION_CONFIG", "RP1_28DOF_ROBOT_XML", "RP1_28DOF_GMR_IK_CONFIG",
    "RP1_28DOF_VISUALIZATION_CONFIG", "TELEOP_ASSETS",
)


def _launch(tmp_path, script, *args, extra_env=None):
    # Run the real launcher and preflight, but record the final teleop call instead of starting it.
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "if sys.argv[1:3] == ['-m', 'roboparty_teleop']:\n"
        "    keys = ('ROS_DOMAIN_ID', 'ROS_LOCALHOST_ONLY', 'RMW_FASTRTPS_USE_QOS_FROM_XML', 'RP1_HUMAN_HEIGHT')\n"
        "    Path(os.environ['LAUNCH_ARGS']).write_text(json.dumps(\n"
        "        {'argv': sys.argv[1:], 'env': {k: os.environ.get(k) for k in keys}}))\n"
        "elif sys.argv[1:2] != ['-c']:\n"
        "    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
    )
    python.chmod(0o755)
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("")
    launch_args = tmp_path / "launch.json"
    env = {key: value for key, value in os.environ.items() if key not in UNSET}
    env.update({
        "ROBOPARTY_TELEOP_PYTHON": str(python), "ROS_SETUP": str(ros_setup), "ROS_DISTRO": "humble",
        "LAUNCH_ARGS": str(launch_args), "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
        **(extra_env or {}),
    })
    result = subprocess.run(["bash", script, *args], cwd=PROJECT_ROOT, env=env,
                            capture_output=True, text=True, timeout=30)
    launched = json.loads(launch_args.read_text()) if launch_args.exists() else None
    return result, launched


@pytest.fixture
def ufo_env(tmp_path):
    model = tmp_path / "backward_encoder.onnx"
    model.write_bytes(b"onnx")
    return {"RP1_HUMAN_HEIGHT": "1.75", "UFO_BACKWARD_ONNX": str(model)}


@pytest.mark.parametrize("script, args, expected", [
    ("scripts/rp1_deploy/wbc.sh", (), ["--check-sdk", "--run"]),
    ("scripts/rp1_deploy/wbc.sh", ("--check",), ["--check-sdk"]),
    ("scripts/rp1_deploy/wbc__sparse5.sh", (), ["--check-sdk", "--run", "--sparse5", "--sparse5-view"]),
    ("scripts/rp1_deploy/wbc__sparse5.sh", ("--no-view",), ["--check-sdk", "--run", "--sparse5"]),
])
def test_wbc_launchers_start_deploy_profile(tmp_path, script, args, expected):
    result, launched = _launch(tmp_path, script, *args)
    assert result.returncode == 0, result.stderr
    assert launched["argv"] == ["-m", "roboparty_teleop", "--config", DEPLOY_CONFIG, *expected]
    assert launched["env"]["RMW_FASTRTPS_USE_QOS_FROM_XML"] == "1"


@pytest.mark.parametrize("script, args, expected", [
    ("scripts/rp1_deploy/ufo.sh", (), ["--check-sdk", "--run"]),
    ("scripts/rp1_deploy/ufo.sh", ("--check",), ["--check-sdk"]),
    ("scripts/run_ros2.sh", ("ufo",), ["--check-sdk", "--run"]),
])
def test_ufo_launcher_starts_ufo_profile(tmp_path, ufo_env, script, args, expected):
    result, launched = _launch(tmp_path, script, *args, extra_env=ufo_env)
    assert result.returncode == 0, result.stderr
    assert launched["argv"] == ["-m", "roboparty_teleop", "--config", UFO_CONFIG, *expected]
    # The deploy Fast DDS profile would override the RELIABLE /ufo/pico_control QoS.
    assert launched["env"] == {"ROS_DOMAIN_ID": "42", "ROS_LOCALHOST_ONLY": "0",
                               "RMW_FASTRTPS_USE_QOS_FROM_XML": None, "RP1_HUMAN_HEIGHT": "1.75"}


def test_ufo_launcher_reads_local_env_file(tmp_path, ufo_env):
    env_file = tmp_path / "xdg/roboparty/ufo.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("".join(f"export {key}={value}\n" for key, value in
                                {**ufo_env, "RP1_HUMAN_HEIGHT": "1.62", "ROS_DOMAIN_ID": "7"}.items()))
    result, launched = _launch(tmp_path, "scripts/rp1_deploy/ufo.sh")
    assert result.returncode == 0, result.stderr
    assert launched["env"]["RP1_HUMAN_HEIGHT"] == "1.62"
    assert launched["env"]["ROS_DOMAIN_ID"] == "7"


@pytest.mark.parametrize("missing", ["RP1_HUMAN_HEIGHT", "UFO_BACKWARD_ONNX"])
def test_ufo_launcher_requires_operator_settings(tmp_path, ufo_env, missing):
    env = {key: value for key, value in ufo_env.items() if key != missing}
    result, launched = _launch(tmp_path, "scripts/rp1_deploy/ufo.sh", extra_env=env)
    assert result.returncode == 1
    assert f"{missing} is not set." in result.stderr
    assert launched is None


def test_ufo_launcher_rejects_missing_model_and_bad_option(tmp_path, ufo_env):
    result, launched = _launch(tmp_path, "scripts/rp1_deploy/ufo.sh",
                               extra_env={**ufo_env, "UFO_BACKWARD_ONNX": str(tmp_path / "missing.onnx")})
    assert result.returncode == 1
    assert f"Required path not found: {tmp_path / 'missing.onnx'}" in result.stderr
    assert launched is None
    result, launched = _launch(tmp_path, "scripts/rp1_deploy/ufo.sh", "--ufo", extra_env=ufo_env)
    assert result.returncode == 2
    assert "Usage:" in result.stderr
    assert launched is None
