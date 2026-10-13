from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from scripts.rp1_deploy.local_full import PROJECT_ROOT, build_parser, deployment_config, load_settings
from dexhand.processes import run_processes
from unified_teleop.config import load_config


@pytest.mark.parametrize("hands", [True, False])
@pytest.mark.parametrize("capture", [True, False])
def test_optional_features_preserve_body_contract(tmp_path, monkeypatch, hands, capture):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    original = PROJECT_ROOT / "configs/rp1_deploy/teleop_ros2_28dof_recording.yaml"
    document = yaml.safe_load(original.read_text())
    values = deployment_config(document, hands=hands, capture=capture)
    target = tmp_path / "teleop.yaml"
    target.write_text(yaml.safe_dump(values))
    actual, expected = load_config(target), load_config(original)
    assert actual.processor_options == expected.processor_options
    assert actual.supervision == expected.supervision
    assert actual.deploy == expected.deploy
    assert actual.outputs == expected.outputs
    assert actual.recording["enabled"] is capture
    assert actual.pico_topics["independent"] is hands
    assert document["recording"]["enabled"] is True


def test_launcher_defaults_and_flags(monkeypatch):
    monkeypatch.delenv("RP1_DEPLOY_CONFIG", raising=False)
    values = load_settings(build_parser().parse_args([]))
    assert values["hands"] and values["capture"]
    assert values["mode"] == "controller"
    values = load_settings(build_parser().parse_args(["--no-hands", "--no-capture", "--hand-mode", "skeleton"]))
    assert not values["hands"] and not values["capture"]
    assert values["mode"] == "skeleton"


def test_hand_exit_does_not_terminate_body_or_peer(tmp_path):
    body, right = tmp_path / "body", tmp_path / "right"
    def program(path, final_delay):
        return [sys.executable, "-c", "import time; from pathlib import Path; time.sleep(0.15); "
                f"Path({str(path)!r}).touch(); time.sleep({final_delay})"]
    result = run_processes({
        "body": program(body, 0.3),
        "left": [sys.executable, "-c", "raise SystemExit(7)"],
        "right": program(right, 10),
    }, critical={"body"})
    assert result == 7
    assert body.exists() and right.exists()


def test_critical_exit_reaps_peer(tmp_path):
    pid_file = tmp_path / "pid"
    result = run_processes({
        "hand": [sys.executable, "-c", "import os,time; from pathlib import Path; "
                 f"Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(10)"],
        "body": [sys.executable, "-c", "import time; time.sleep(0.2); raise SystemExit(3)"],
    }, critical={"body"})
    assert result == 3
    assert not Path(f"/proc/{pid_file.read_text()}").exists()


def test_dry_run_does_not_start_ros_workers():
    result = subprocess.run(["bash", str(PROJECT_ROOT / "scripts/rp1_deploy/run_local_full.sh"),
                             "--dry-run", "--no-hands", "--no-capture"],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert "Hands: False" in result.stdout
