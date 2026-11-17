"""Portable fixtures model Linux installation files; never run ROS or SDKs."""
from pathlib import Path

import pytest

from rp_webui import modes
from rp_webui.environment import basic_environment


@pytest.fixture
def installation(tmp_path, monkeypatch):
    project = tmp_path / "rp_teleop"
    monkeypatch.setattr(modes, "TELEOP_DIR", project)
    for name in ("configs/teleop/pnlink.yaml", "configs/teleop/pn_demo.yaml",
                 "scripts/ros_environment.sh", ".venv/bin/python", "configs/ros/fastdds_robot_link.xml"):
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    ros = tmp_path / "jazzy/setup.bash"
    ros.parent.mkdir()
    ros.touch()
    return project, ros


def test_mock_and_windows_do_not_probe_commands():
    def forbidden(_):
        raise AssertionError("should not probe commands")
    assert basic_environment("pnlink", mock=True, which=forbidden)["status"] == "unknown"
    assert basic_environment("pnlink", platform="win32", which=forbidden)["status"] == "unsupported"


def test_basic_files_not_claimed_as_ros_health(installation):
    _, ros = installation
    result = basic_environment("pnlink", platform="linux", environ={}, which=lambda _: "/bin/tool", ros_setup=ros)
    assert result["status"] == "ok"
    assert "不代表" in result["message"]
    assert next(i for i in result["items"] if i["id"] == "capture")["status"] == "unknown"


def test_missing_required_tools_and_explicit_capture(installation):
    project, ros = installation
    result = basic_environment("pnlink", platform="linux", environ={"CAPTURE_SETUP": str(project / "missing")},
                               which=lambda name: None if name == "uv" else "/bin/tool", ros_setup=ros)
    assert result["status"] == "failed"
    assert {i["id"] for i in result["items"] if i["status"] == "failed"} == {"uv", "capture"}


def test_demo_does_not_require_robot_route_or_dds(installation):
    project, ros = installation
    (project / "configs/ros/fastdds_robot_link.xml").unlink()
    result = basic_environment("pn_demo", platform="linux", environ={}, which=lambda name: None if name == "ip" else "/bin/tool", ros_setup=ros)
    assert result["status"] == "ok"
    assert not {"ip", "dds"}.intersection(i["id"] for i in result["items"])


def test_external_dds_is_read_only_and_missing_file_reported(installation, tmp_path):
    _, ros = installation
    explicit = tmp_path / "engineer.xml"
    explicit.write_text("unchanged", encoding="utf-8")
    args = dict(platform="linux", environ={"FASTRTPS_DEFAULT_PROFILES_FILE": str(explicit)},
                which=lambda _: "/bin/tool", ros_setup=ros)
    assert basic_environment("pnlink", **args)["status"] == "ok"
    assert explicit.read_text() == "unchanged"
    explicit.unlink()
    assert basic_environment("pnlink", **args)["status"] == "failed"


def test_configured_capture_setup_counts_like_launch(installation, tmp_path):
    _, ros = installation
    configured = tmp_path / "capture/setup.bash"
    configured.parent.mkdir()
    configured.touch()
    args = dict(platform="linux", environ={}, which=lambda _: "/bin/tool", ros_setup=ros)
    item = lambda r: next(i for i in r["items"] if i["id"] == "capture")
    assert item(basic_environment("pnlink", capture_setup=str(configured), **args))["status"] == "ok"
    missing = basic_environment("pnlink", capture_setup=str(tmp_path / "missing"), **args)
    assert item(missing)["status"] == "failed" and missing["status"] == "failed"
