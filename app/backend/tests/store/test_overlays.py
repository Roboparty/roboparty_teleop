"""Immutable rp_teleop config overlays and Fast DDS interface overlays."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from rp_app.config import AppConfig
from rp_app.store.overlays import build_dds_overlay, build_teleop_overlay

ROBOT_IP = "192.168.137.42"


@pytest.mark.parametrize("device", ["pnlink", "pico"])
def test_build_teleop_overlay_resolves_all_paths(tmp_path: Path, mock_cfg: AppConfig, device: str) -> None:
    def build():
        return build_teleop_overlay(
            teleop_dir=mock_cfg.teleop_dir,
            overlays_root=tmp_path / "overlays",
            device=device,
            task="pick_cup_v2",
            performance_dir=tmp_path / "perf",
        )

    res = build()
    assert res.config_path.is_file()
    assert res.recording_path.is_file()

    doc = yaml.safe_load(res.config_path.read_text(encoding="utf-8"))
    for key in ("robot", "hands", "body", "controller", "dj06", "gamepad", "recording"):
        assert Path(doc[key]).is_absolute()
        assert Path(doc[key]).is_file()

    rec_doc = yaml.safe_load(res.recording_path.read_text(encoding="utf-8"))
    assert rec_doc["task"] == "pick_cup_v2"
    assert Path(doc["logging"]["performance_dir"]) == (tmp_path / "perf").resolve()

    # Deterministic immutable hash reuse.
    assert build().config_hash == res.config_hash


def test_build_dds_overlay(tmp_path: Path, mock_cfg: AppConfig) -> None:
    out = build_dds_overlay(teleop_dir=mock_cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip=ROBOT_IP)
    assert out.is_file()
    assert ROBOT_IP in out.read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        build_dds_overlay(teleop_dir=mock_cfg.teleop_dir, overlays_root=tmp_path / "overlays", interface_ip="not-an-ip")


def test_build_dds_overlay_template_change_produces_new_hash(tmp_path: Path) -> None:
    teleop_dir = tmp_path / "teleop"
    tpl_path = teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
    tpl_path.parent.mkdir(parents=True)
    xml_v1 = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">'
        "<transport_descriptors><transport_descriptor>"
        "<interfaceWhiteList><address>127.0.0.1</address></interfaceWhiteList>"
        "<maxMessageSize>65500</maxMessageSize>"
        "</transport_descriptor></transport_descriptors></profiles>\n"
    )
    tpl_path.write_text(xml_v1, encoding="utf-8")

    def build() -> Path:
        return build_dds_overlay(teleop_dir=teleop_dir, overlays_root=tmp_path / "overlays", interface_ip=ROBOT_IP)

    out1 = build()
    assert build() == out1

    tpl_path.write_text(xml_v1.replace("65500", "131000"), encoding="utf-8")
    out2 = build()
    assert out2 != out1
    assert out2.parent != out1.parent
    content2 = out2.read_text(encoding="utf-8")
    assert ROBOT_IP in content2
    assert "131000" in content2
