from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from roboparty_teleop.integrations import create_rp1_gmr, import_gmr_solver


def _install_fake_gmr(monkeypatch, *, captured: dict, xml_dict: dict, ik_dict: dict):
    class FakeGMR:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    params = types.ModuleType("general_motion_retargeting.params")
    params.ROBOT_XML_DICT = xml_dict
    params.IK_CONFIG_DICT = ik_dict

    motion_retarget = types.ModuleType("general_motion_retargeting.motion_retarget")
    motion_retarget.GeneralMotionRetargeting = FakeGMR

    package = types.ModuleType("general_motion_retargeting")
    package.params = params
    package.motion_retarget = motion_retarget

    monkeypatch.setitem(sys.modules, "general_motion_retargeting", package)
    monkeypatch.setitem(sys.modules, "general_motion_retargeting.params", params)
    monkeypatch.setitem(sys.modules, "general_motion_retargeting.motion_retarget", motion_retarget)
    return FakeGMR


def test_create_rp1_gmr_requires_robot_xml_and_ik_config(tmp_path):
    xml = tmp_path / "robot.xml"
    ik = tmp_path / "ik.json"
    xml.write_text("<mujoco/>", encoding="utf-8")
    ik.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="robot_xml"):
        create_rp1_gmr(target_robot="rp1_3_24dof", ik_config=str(ik))
    with pytest.raises(ValueError, match="ik_config"):
        create_rp1_gmr(target_robot="rp1_3_24dof", robot_xml=str(xml))
    with pytest.raises(ValueError, match="official GMR"):
        create_rp1_gmr(target_robot="rp1_3_24dof")


def test_create_rp1_gmr_rejects_missing_files(tmp_path):
    xml = tmp_path / "robot.xml"
    xml.write_text("<mujoco/>", encoding="utf-8")
    with pytest.raises(ValueError, match="ik_config not found"):
        create_rp1_gmr(robot_xml=str(xml), ik_config=str(tmp_path / "missing.json"))


def test_create_rp1_gmr_injects_official_registry(tmp_path, monkeypatch):
    xml = tmp_path / "robot.xml"
    ik = tmp_path / "ik.json"
    xml.write_text("<mujoco/>", encoding="utf-8")
    ik.write_text("{}", encoding="utf-8")
    captured: dict = {}
    xml_dict: dict = {"unitree_g1": Path("/g1.xml")}
    ik_dict: dict = {"xrobot": {"unitree_g1": Path("/xrobot_to_g1.json")}}
    _install_fake_gmr(monkeypatch, captured=captured, xml_dict=xml_dict, ik_dict=ik_dict)

    create_rp1_gmr(
        target_robot="rp1_3_24dof",
        actual_human_height=1.8,
        robot_xml=str(xml),
        ik_config=str(ik),
        verbose=False,
    )

    assert xml_dict["rp1_3_24dof"] == xml.resolve()
    assert ik_dict["xrobot"]["rp1_3_24dof"] == ik.resolve()
    assert ik_dict["xrobot"]["unitree_g1"] == Path("/xrobot_to_g1.json")
    assert captured == {
        "src_human": "xrobot",
        "tgt_robot": "rp1_3_24dof",
        "actual_human_height": 1.8,
        "verbose": False,
    }


def test_import_gmr_solver_skips_package_init(tmp_path, monkeypatch):
    package_dir = tmp_path / "general_motion_retargeting"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        "raise RuntimeError('official package init must not run')\n",
        encoding="utf-8",
    )
    (package_dir / "params.py").write_text(
        "ROBOT_XML_DICT = {}\nIK_CONFIG_DICT = {}\n",
        encoding="utf-8",
    )
    (package_dir / "motion_retarget.py").write_text(
        "from .params import IK_CONFIG_DICT, ROBOT_XML_DICT\n"
        "class GeneralMotionRetargeting:\n"
        "    pass\n",
        encoding="utf-8",
    )
    for name in list(sys.modules):
        if name == "general_motion_retargeting" or name.startswith("general_motion_retargeting."):
            del sys.modules[name]
    monkeypatch.syspath_prepend(str(tmp_path))

    solver, ik_dict, xml_dict = import_gmr_solver()
    assert solver.__name__ == "GeneralMotionRetargeting"
    assert xml_dict == {}
    assert ik_dict == {}
