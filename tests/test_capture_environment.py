import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from scripts.rp1_deploy.local_full import build_parser, load_settings


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "scripts/lib/resolve_capture_environment.sh"


def run_helper(tmp_path, *, enabled=True, setup=None, available=False):
    document = yaml.safe_load((ROOT / "configs/rp1_deploy/teleop_ros2_28dof_recording.yaml").read_text())
    document["recording"]["enabled"] = enabled
    config = tmp_path / "teleop.yaml"
    config.write_text(yaml.safe_dump(document))
    environment = dict(os.environ)
    environment.update(XR_SOURCE_MODE="polling", PYTHONPATH=str(ROOT),
                       TEST_INTERFACES_READY="1" if available else "0")
    environment.pop("CAPTURE_SETUP", None)
    loaded_setup = tmp_path / "loaded setup.bash"
    if available:
        marker = tmp_path / "loaded prefix/share/ament_index/resource_index/packages/capture_recorder"
        marker.parent.mkdir(parents=True)
        marker.write_text("")
        loaded_setup = tmp_path / "loaded prefix/setup.bash"
        loaded_setup.write_text('export TEST_INTERFACES_READY=1\n')
        environment["AMENT_PREFIX_PATH"] = str(tmp_path / "loaded prefix")
    if setup is not None:
        environment["CAPTURE_SETUP"] = str(setup)
    return subprocess.run([
        "bash", "-c", '''
set -eu
source "$1"
_capture_interfaces_available() {
  if [[ "${TEST_INTERFACES_READY:-0}" == 1 ]]; then
    echo "Capture interfaces ready from test installation"
    return 0
  fi
  echo "Capture interfaces unavailable: missing VideoPacket" >&2
  return 1
}
resolve_capture_environment "$2" "$3" "$4"
[[ $- == *u* ]]
''', "capture-test", str(HELPER), sys.executable, str(config), str(tmp_path / "teleop"),
    ], env=environment, text=True, capture_output=True, timeout=10)


def test_automatic_repository_setup(tmp_path):
    (tmp_path / "teleop").mkdir()
    setup = tmp_path / "teleop/install/capture_interfaces/setup.bash"
    setup.parent.mkdir(parents=True)
    setup.write_text('export TEST_INTERFACES_READY=1\n')
    result = run_helper(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Capture interfaces ready" in result.stderr


def test_disabled_capture_ignores_bad_setup(tmp_path):
    result = run_helper(tmp_path, enabled=False, setup=tmp_path / "missing")
    assert result.returncode == 0, result.stderr
    assert "Loading" not in result.stderr


def test_loaded_interfaces_need_no_setup(tmp_path):
    result = run_helper(tmp_path, available=True)
    assert result.returncode == 0, result.stderr
    assert "Capture interfaces ready" in result.stderr


def test_explicit_setup_takes_precedence_over_loaded_interfaces(tmp_path):
    result = run_helper(tmp_path, available=True, setup=tmp_path / "missing")
    assert result.returncode != 0
    assert "setup not found" in result.stderr


@pytest.mark.parametrize("source,success", [
    ('export TEST_INTERFACES_READY=1\n', True),
    ('export TEST_INTERFACES_READY=0\n', False),
    ('return 3\n', False),
])
def test_explicit_setup_with_spaces_and_validation(tmp_path, source, success):
    setup = tmp_path / "capture setup.bash"
    setup.write_text(source)
    result = run_helper(tmp_path, setup=setup)
    assert (result.returncode == 0) is success
    if not success:
        assert "capture" in result.stderr.lower()


def test_setup_override_precedence_and_relative_path(tmp_path, monkeypatch):
    monkeypatch.delenv("CAPTURE_SETUP", raising=False)
    config = tmp_path / "full.yaml"
    config.write_text(yaml.safe_dump({
        "body_config": "body.yaml", "hands": {"enabled": False},
        "capture": {"enabled": True, "setup": "interfaces/setup.bash"},
    }))
    arguments = ["--config", str(config)]
    assert load_settings(build_parser().parse_args(arguments))["capture_setup"] == tmp_path / "interfaces/setup.bash"
    monkeypatch.setenv("CAPTURE_SETUP", str(tmp_path / "environment.bash"))
    assert load_settings(build_parser().parse_args(arguments))["capture_setup"] == tmp_path / "environment.bash"
    arguments += ["--capture-setup", str(tmp_path / "cli.bash")]
    assert load_settings(build_parser().parse_args(arguments))["capture_setup"] == tmp_path / "cli.bash"


def test_old_sibling_is_not_automatically_loaded(tmp_path):
    setup = tmp_path / "roboparty_capture/install/teleop_interfaces/setup.bash"
    setup.parent.mkdir(parents=True)
    setup.write_text('export TEST_INTERFACES_READY=1\n')
    result = run_helper(tmp_path)
    assert result.returncode != 0
    assert "No complete capture" in result.stderr
    assert "build_capture_interfaces.sh" in result.stderr


def test_repository_setup_precedes_current_environment(tmp_path):
    setup = tmp_path / "teleop/install/capture_interfaces/setup.bash"
    setup.parent.mkdir(parents=True)
    setup.write_text('return 7\n')
    result = run_helper(tmp_path, available=True)
    assert result.returncode != 0
    assert "Failed to source" in result.stderr


def test_explicit_setup_precedes_repository_setup(tmp_path):
    setup = tmp_path / "teleop/install/capture_interfaces/setup.bash"
    setup.parent.mkdir(parents=True)
    setup.write_text('export TEST_INTERFACES_READY=1\n')
    result = run_helper(tmp_path, setup=tmp_path / "missing")
    assert result.returncode != 0
    assert "setup not found" in result.stderr
