"""Runtime configuration: data directories and environment overrides."""

from __future__ import annotations

from pathlib import Path

import pytest

from rp_app.config import RobotConfig, load_config


def test_default_data_dirs_and_takeover_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RP_APP_DATA_DIR", raising=False)
    monkeypatch.delenv("RP_APP_TAKEOVER_STOP", raising=False)
    mock = load_config(mock_mode=True)
    production = load_config(mock_mode=False)
    assert mock.data_dir == mock.backend_dir / "data" / "mock"
    assert production.data_dir == production.backend_dir / "data" / "production"
    assert not production.takeover_stop_enabled

    monkeypatch.setenv("RP_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RP_APP_TAKEOVER_STOP", "1")
    override = load_config(mock_mode=False)
    assert override.data_dir == tmp_path
    assert override.takeover_stop_enabled


def test_pc_server_preference_is_read_from_runtime_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RP_PICO_PC_SERVER_IP", " 192.168.20.44 ")
    assert load_config(mock_mode=False, data_dir=tmp_path).pico_pc_server_ip == "192.168.20.44"


@pytest.mark.parametrize("profile", ["", "assets/custom.xml"])
def test_robot_dds_profile_override(monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    monkeypatch.setenv("RP_ROBOT_DDS_PROFILE", profile)
    assert load_config().robot.control_dds_profile == (profile or RobotConfig().control_dds_profile)


@pytest.mark.parametrize(("raw", "expected"), [
    ("  ", RobotConfig().sessions),
    (", ,", ()),
    (" capture, , joy ", ("capture", "joy")),
])
def test_robot_sessions_override(monkeypatch: pytest.MonkeyPatch, raw: str, expected: tuple[str, ...]) -> None:
    monkeypatch.setenv("RP_ROBOT_SESSIONS", raw)
    assert load_config().robot.sessions == expected


def test_task_source_defaults_to_local_and_respects_explicit_override(tmp_path, monkeypatch):
    monkeypatch.delenv("RP_TASK_SOURCE", raising=False)
    assert load_config(mock_mode=False, data_dir=tmp_path).task_source == "local"
    assert load_config(mock_mode=True, data_dir=tmp_path).task_source == "local"
    monkeypatch.setenv("RP_TASK_SOURCE", "mock")
    assert load_config(mock_mode=False, data_dir=tmp_path).task_source == "mock"


@pytest.mark.parametrize("password", ["admin", "", "   "])
def test_production_lan_refuses_default_or_empty_password(mock_cfg, password):
    from dataclasses import replace
    from rp_app.gateway import create_app
    with pytest.raises(ValueError, match="RP_APP_ADMIN_PASSWORD"):
        create_app(replace(mock_cfg, mock_mode=False, allow_lan=True, admin_password=password))


def test_production_lan_accepts_configured_password(mock_cfg):
    from dataclasses import replace
    from rp_app.gateway import create_app
    app = create_app(replace(mock_cfg, mock_mode=False, allow_lan=True, admin_password="release-test-password"))
    app.state.runtime.store.close()


async def test_explicit_disabled_platform_keeps_local_identity_without_demo_tasks(tmp_path, monkeypatch):
    from rp_app.platform import build_platform, PlatformUnavailable
    monkeypatch.delenv("RP_TASK_SOURCE", raising=False)
    monkeypatch.setenv("RP_TASK_SOURCE", "disabled")
    cfg = load_config(mock_mode=False, data_dir=tmp_path)
    platform = build_platform(cfg)
    assert (await platform.get_me()).account_id.startswith("local:")
    with pytest.raises(PlatformUnavailable, match="未配置"):
        await platform.list_assignments(None, {})
    assert not cfg.platform_fixture_path.exists()
