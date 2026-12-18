"""Interface packaging and both launcher paths without ROS or hardware dependencies."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "interfaces/capture_recorder"
SNAPSHOT = ROOT / "app/backend/tests/fixtures/wbc_v6"
INTERFACE_SHA256 = {
    "msg/RecordingStatus.msg": "53e2c1459091598ac65b628e959d057ecaed7313ef37624079da8c647f2cae93",
    "msg/VideoPacket.msg": "7f213228569d29d09175595709c7a74a7bbe14c88b912ba649b7d372f3e368ec",
    "msg/VectorSample.msg": "31731327dac3e4025b12a228743e0db9e57e3710328ff13349b5f9a5e1391ffa",
    "srv/StartRecording.srv": "c7305b122e5aecc8fd8b59bdf197c8338811a15937888468f777641f8614e3d9",
    "srv/StopRecording.srv": "9597c08d6a338ff9ed3c2eb56ba0b582333732a6802317bb7147b2a324a5d103",
}
INTERFACES = tuple(INTERFACE_SHA256)


def definition(path):
    return [line.split("#", 1)[0].strip() for line in path.read_text().splitlines()
            if line.split("#", 1)[0].strip()]


@pytest.mark.parametrize("name", INTERFACES)
def test_production_interfaces_match_pinned_wbc_snapshot(name):
    import hashlib

    production = (PACKAGE / name).read_bytes()
    snapshot = (SNAPSHOT / name).read_bytes()
    assert production == snapshot
    assert hashlib.sha256(production).hexdigest() == INTERFACE_SHA256[name]
    assert f'"{name}"' in (PACKAGE / "CMakeLists.txt").read_text()


def test_interface_package_has_no_recorder_or_ego_dependencies():
    package = ET.parse(PACKAGE / "package.xml").getroot()
    assert package.findtext("name") == "capture_recorder"
    assert package.findtext("member_of_group") == "rosidl_interface_packages"
    dependencies = {node.text for node in package if node.tag.endswith("depend")}
    assert dependencies == {"ament_cmake", "builtin_interfaces", "rosidl_default_generators", "rosidl_default_runtime"}
    assert "add_executable" not in (PACKAGE / "CMakeLists.txt").read_text()


@pytest.fixture
def fake_repo(tmp_path):
    root = tmp_path / "repository with spaces"
    (root / "rp_teleop/scripts").mkdir(parents=True)
    (root / "scripts/lib").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/lib/capture_interfaces.sh", root / "scripts/lib")
    # The fake checker models an unavailable module and reports the loaded install.
    (root / "scripts/check_capture_interfaces.py").write_text('''
import os, sys
if os.environ.get("TEST_INTERFACES_READY") != "1":
    print("Capture interfaces unavailable: missing VideoPacket", file=sys.stderr)
    sys.exit(1)
print("Capture interfaces ready from " + os.environ.get("TEST_INSTALL", "current"))
''')
    prefix = root / "system prefix"
    marker = prefix / "share/ament_index/resource_index/packages/capture_recorder"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    (prefix / "setup.bash").write_text('export TEST_INTERFACES_READY=1 TEST_INSTALL=loaded\n')
    underlay = root / "underlay.bash"
    underlay.write_text('export TEST_ROS_LOADED=1\n')
    loader = (ROOT / "rp_teleop/scripts/ros_environment.sh").read_text()
    (root / "rp_teleop/scripts/ros_environment.sh").write_text(
        loader.replace("/opt/ros/humble/setup.bash", str(underlay)))
    return root


def run_loader(root, *, mode="required", setup=None, loaded=False, nounset=True, flags=None):
    env = dict(os.environ)
    env.pop("CAPTURE_SETUP", None)
    env.pop("TEST_INSTALL", None)
    env["TEST_INTERFACES_READY"] = "1" if loaded else "0"
    if loaded:
        marker_prefix = root / "system prefix"
        env["AMENT_PREFIX_PATH"] = str(marker_prefix)
    else:
        env.pop("AMENT_PREFIX_PATH", None)
    if setup is not None:
        env["CAPTURE_SETUP"] = str(setup)
    shell = '''
set -e
source "$1/rp_teleop/scripts/ros_environment.sh"
if [[ "$2" == yes ]]; then set -u; fi
if [[ "$3" == flags ]]; then
  shift 3
  rp_source_teleop_ros "$TEST_ROOT/rp_teleop" "$@"
else
  rp_source_ros "$1/rp_teleop" "$3"
fi
[[ "$TEST_ROS_LOADED" == 1 ]]
if [[ "$TEST_NOUNSET" == yes ]]; then [[ $- == *u* ]]; else [[ $- != *u* ]]; fi
printf 'success %s\\n' "${CAPTURE_SETUP:-none}"
'''
    env.update(TEST_ROOT=str(root), TEST_NOUNSET="yes" if nounset else "no")
    return subprocess.run(["bash", "--noprofile", "--norc", "-c", shell, "test", str(root),
                           "yes" if nounset else "no", "flags" if flags is not None else mode,
                           *(flags or [])], env=env, text=True, capture_output=True, timeout=10)


def install_fake(root, contents='export TEST_INTERFACES_READY=1 TEST_INSTALL=repository\n'):
    setup = root / "install/capture_interfaces/setup.bash"
    setup.parent.mkdir(parents=True, exist_ok=True)
    setup.write_text(contents)
    return setup


@pytest.mark.parametrize("nounset", [True, False])
def test_app_loader_discovers_repository_install_and_preserves_shell_flags(fake_repo, nounset):
    setup = install_fake(fake_repo)
    result = run_loader(fake_repo, nounset=nounset)
    assert result.returncode == 0, result.stderr
    assert str(setup) in result.stdout
    assert "ready from repository" in result.stderr
    # Probe stdout is reserved for its JSON Lines protocol.
    assert "Loading capture" not in result.stdout


def test_app_loader_uses_complete_current_environment(fake_repo):
    result = run_loader(fake_repo, loaded=True)
    assert result.returncode == 0, result.stderr
    assert "ready from loaded" in result.stderr
    assert str(fake_repo / "system prefix/setup.bash") in result.stdout


def test_app_loader_rejects_incomplete_environment(fake_repo):
    result = run_loader(fake_repo)
    assert result.returncode != 0
    assert "missing VideoPacket" in result.stderr
    assert "build_capture_interfaces.sh" in result.stderr


@pytest.mark.parametrize("contents,expected", [
    ('export TEST_INTERFACES_READY=0\n', "unavailable after loading"),
    ('return 9\n', "Failed to source"),
])
def test_app_loader_rejects_broken_repository_install_even_with_loaded_environment(fake_repo, contents, expected):
    install_fake(fake_repo, contents)
    result = run_loader(fake_repo, loaded=True)
    assert result.returncode != 0
    assert expected in result.stderr


def test_app_loader_explicit_missing_path_never_falls_back(fake_repo):
    install_fake(fake_repo)
    result = run_loader(fake_repo, setup=fake_repo / "missing", loaded=True)
    assert result.returncode != 0
    assert "setup not found" in result.stderr


def test_app_loader_explicit_setup_overrides_repository(fake_repo):
    install_fake(fake_repo, 'return 9\n')
    setup = fake_repo / "custom setup.bash"
    setup.write_text('export TEST_INTERFACES_READY=1 TEST_INSTALL=explicit\n')
    result = run_loader(fake_repo, setup=setup)
    assert result.returncode == 0, result.stderr
    assert "ready from explicit" in result.stderr


@pytest.mark.parametrize("flags,required", [
    ([], False), (["--no-recording"], False), (["--recording"], True),
    (["--recording", "--no-recording"], False),
    (["--no-recording", "--recording"], True),
])
def test_teleop_recording_flags_control_interface_loading(fake_repo, flags, required):
    result = run_loader(fake_repo, setup=fake_repo / "missing", flags=flags)
    assert (result.returncode != 0) is required
    assert ("setup not found" in result.stderr) is required


def test_disabled_mode_ignores_invalid_interface_setup(fake_repo):
    result = run_loader(fake_repo, mode="disabled", setup=fake_repo / "missing")
    assert result.returncode == 0, result.stderr
    assert "Loading capture" not in result.stderr


@pytest.mark.parametrize("arguments,expected", [
    (["--help"], "Usage"), (["--jobs", "0"], "positive integer"),
    (["--jobs"], "Missing value"), (["--unknown"], "Unknown argument"),
    (["--ros-setup", "/opt/ros/jazzy/setup.bash"], "Unknown argument"),
    (["--python", "/usr/bin/python3.12"], "Unknown argument"),
])
def test_build_script_arguments(arguments, expected):
    result = subprocess.run(["bash", str(ROOT / "scripts/build_capture_interfaces.sh"), *arguments],
                            text=True, capture_output=True, timeout=10)
    assert (result.returncode == 0) is (arguments == ["--help"])
    assert expected in result.stdout + result.stderr


@pytest.mark.parametrize("failure", [None, "missing_message", "type_support"])
def test_runtime_checker_validates_all_five_types(monkeypatch, capsys, failure):
    def module(name, **attributes):
        value = ModuleType(name)
        value.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, value)
    module("ament_index_python")
    module("ament_index_python.packages", get_package_prefix=lambda _: "/test/install/capture_recorder")
    module("rclpy")
    checked = []
    def check(value):
        checked.append(value.__name__)
        if failure == "type_support" and value.__name__ == "VideoPacket":
            raise RuntimeError("wrong architecture")
    module("rclpy.type_support", check_for_type_support=check)
    module("capture_recorder")
    messages = {name: type(name, (), {}) for name in ("RecordingStatus", "VideoPacket", "VectorSample")}
    if failure == "missing_message":
        messages.pop("VideoPacket")
    module("capture_recorder.msg", **messages)
    module("capture_recorder.srv", **{name: type(name, (), {}) for name in ("StartRecording", "StopRecording")})
    spec = importlib.util.spec_from_file_location("check_capture_interfaces", ROOT / "scripts/check_capture_interfaces.py")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    assert checker.main() == (0 if failure is None else 1)
    output = capsys.readouterr()
    if failure is None:
        assert len(checked) == 5
        assert "/test/install" in output.out
    else:
        assert "unavailable" in output.err
