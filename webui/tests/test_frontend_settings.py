"""Execute the real setup initialization in Node, without DOM/network stubs."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

WEBUI = Path(__file__).resolve().parents[1]


def node():
    found = shutil.which("node")
    if not found:
        candidates = list((WEBUI / ".venv").glob("lib/python*/site-packages/playwright/driver/node"))
        found = str(candidates[0]) if candidates else None
    if not found:
        pytest.skip("requires Node or Playwright's bundled Node")
    return found


def run_node(script):
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def section(start, end):
    source = (WEBUI / "static/app.js").read_text()
    first = source.index(start)
    return source[first:source.index(end, first)]


def initialize(saved, *, denied=False):
    script = "const localStorage = {getItem(){" + (
        "throw new Error('denied');" if denied else "return " + json.dumps(saved) + ";"
    ) + "},setItem(){throw new Error('quota');}};\n" + section("const SETUP_KEY", "const TASK_RE")
    return run_node(script + "\nsaveSetup(); console.log(JSON.stringify(setup));")


@pytest.mark.parametrize("saved", [None, "{bad", "null", "[]", '"text"',
                                  '{"publish":"false","recording":1}'])
def test_defaults_are_cli_safe_and_malformed_storage_is_ignored(saved):
    setup = initialize(saved)
    assert setup["publish"] is False and setup["recording"] is False
    assert setup["mode"] == "pnlink"


def test_storage_security_error_does_not_break_page():
    assert initialize(None, denied=True)["publish"] is False


def test_explicit_boolean_preferences_preserved_but_retired_input_is_ignored():
    setup = initialize('{"dj06":true,"gamepad":true,"publish":true,"recording":true,"mode":"pn_demo"}')
    assert setup["gamepad"] is True and setup["publish"] is True and setup["recording"] is True
    assert setup["mode"] == "pn_demo" and "dj06" not in setup


def test_old_server_cannot_reintroduce_retired_choices_on_refresh():
    script = """
const grid = {innerHTML: '', querySelectorAll: () => []};
const $ = () => grid, esc = String, ICONS = {};
const hello = {modes: [
  {id: 'pnlink', label: 'PN-Link', available: true, checklist: ['急停有人看守', '使用 DJ06 时已在系统蓝牙中连接']},
  {id: 'pico_skeleton', label: 'PICO 骨骼手', available: false, checklist: []},
  {id: 'pico_controller', label: 'PICO 手柄', available: false, checklist: []},
]};
""" + section("function consoleModes", "function ensureSetupMode") + section("function renderModes", "function renderSetupForm")
    result = run_node(script + "\nhello.modes = consoleModes(hello.modes); renderModes();"
                      + "\nconsole.log(JSON.stringify({html: grid.innerHTML, checklist: hello.modes[0].checklist}));")
    assert "pico_skeleton" not in result["html"] and "PICO 手柄" in result["html"]
    assert result["html"].count("disabled") == 1  # Missing configs still disable supported modes.
    assert result["checklist"] == ["急停有人看守"]


@pytest.mark.parametrize("saved, pn_available, expected, saves", [
    ("pico_skeleton", True, "pnlink", 1), ("pico_skeleton", False, "pico_controller", 1),
    ("removed_mode", True, "pnlink", 1), ("pnlink", True, "pnlink", 0),
    ("pico_controller", True, "pico_controller", 0), ("pn_demo", True, "pn_demo", 0),
])
def test_mode_falls_back_only_when_the_saved_choice_is_unavailable(saved, pn_available, expected, saves):
    modes = [{"id": mode, "available": mode != "pnlink" or pn_available}
             for mode in ("pnlink", "pico_controller", "pn_demo")]
    script = (f"const hello = {{modes: {json.dumps(modes)}}};\n"
              f"const setup = {{mode: {json.dumps(saved)}, gamepad: true}};\n"
              "let saves = 0; const saveSetup = () => { saves++; };\n"
              + section("function ensureSetupMode", "const TASK_RE"))
    assert run_node(script + "\nensureSetupMode(); console.log(JSON.stringify({...setup, saves}));") == {
        "mode": expected, "gamepad": True, "saves": saves}
