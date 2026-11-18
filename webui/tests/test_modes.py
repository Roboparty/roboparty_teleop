"""Launch options and the generated per-run config copy."""

from pathlib import Path

import pytest
import yaml

from rp_webui import modes


@pytest.mark.parametrize("mode", modes.MODES, ids=lambda m: m.id)
def test_runtime_config_is_self_contained(tmp_path, mode):
    if not (modes.TELEOP_DIR / mode.config).is_file():
        pytest.skip("rp_teleop config not present")
    original_text = (modes.TELEOP_DIR / mode.config).read_text(encoding="utf-8")
    path = modes.runtime_config(mode, "pick_cup", out_dir=tmp_path)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in modes.PATH_KEYS:
        if isinstance(doc.get(key), str):
            assert Path(doc[key]).is_absolute() and Path(doc[key]).is_file(), key
    assert doc["recording"]["task"] == "pick_cup"
    assert doc["recording"]["enabled"] is False, "--recording still decides whether recording is enabled"
    assert Path(doc["logging"]["performance_dir"]).is_absolute()
    provider = doc.get("pn", {}).get("provider", {})
    if provider.get("kind") == "jsonl":
        assert Path(provider["path"]).is_file()
    assert (modes.TELEOP_DIR / mode.config).read_text(encoding="utf-8") == original_text, "original untouched"


def test_runtime_config_loads_in_rp_teleop(tmp_path):
    """Full validation when rp_teleop's dependencies are importable (Ubuntu dev env)."""
    pytest.importorskip("numpy")
    import sys
    sys.path.insert(0, str(modes.TELEOP_DIR / "src"))
    try:
        live_config = pytest.importorskip("rp_teleop.live_config")
    finally:
        sys.path.pop(0)
    for mode in modes.MODES:
        config = live_config.LiveConfig.load(modes.runtime_config(mode, "abc", out_dir=tmp_path))
        assert config.recording["task"] == "abc"


def test_launch_options():
    options = modes.LaunchOptions.parse({"mode": "pnlink", "dj06": True, "publish": True, "recording": True,
                                         "task": "pick_cup"})
    assert options.flags() == ["--dj06", "--publish", "--recording"]
    assert modes.LaunchOptions.parse({"mode": "pico_controller"}).flags() == []
    demo = modes.LaunchOptions.parse({"mode": "pn_demo", "recording": True, "task": "x"})
    assert not demo.recording, "demo never records"
    with pytest.raises(ValueError):
        modes.LaunchOptions.parse({"mode": "nope"})
    with pytest.raises(ValueError):
        modes.LaunchOptions.parse({"mode": "pnlink", "recording": True, "task": "有 空格"})
    # An invalid task is irrelevant when recording is off.
    assert modes.LaunchOptions.parse({"mode": "pnlink", "task": "有 空格"}).flags() == []


def test_default_task_from_existing_config():
    assert modes.default_task() == "teleop"


def test_console_modes_exclude_retired_choices():
    rows = modes.public_modes()
    assert [m["id"] for m in rows] == ["pnlink", "pico_controller", "pn_demo"]
    assert all("DJ06" not in " ".join(m["checklist"]) for m in rows)
    for item in rows:
        assert item["available"] is (modes.TELEOP_DIR / modes.MODES_BY_ID[item["id"]].config).is_file()
    with pytest.raises(ValueError):
        modes.LaunchOptions.parse({"mode": "pico_skeleton"})
