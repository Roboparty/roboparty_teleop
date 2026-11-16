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


def initialize(saved, *, denied=False):
    source = (WEBUI / "static/app.js").read_text()
    section = source[source.index("const SETUP_KEY"):source.index("const TASK_RE")]
    script = "const localStorage = {getItem(){" + (
        "throw new Error('denied');" if denied else "return " + json.dumps(saved) + ";"
    ) + "},setItem(){throw new Error('quota');}};\n" + section
    script += "\nsaveSetup(); console.log(JSON.stringify(setup));"
    result = subprocess.run([node(), "-e", script], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("saved", [None, "{bad", "null", "[]", '"text"',
                                  '{"publish":"false","recording":1}'])
def test_defaults_are_cli_safe_and_malformed_storage_is_ignored(saved):
    setup = initialize(saved)
    assert setup["publish"] is False and setup["recording"] is False
    assert setup["mode"] == "pnlink"


def test_storage_security_error_does_not_break_page():
    assert initialize(None, denied=True)["publish"] is False


def test_explicit_boolean_preferences_preserved():
    setup = initialize('{"publish":true,"recording":true,"mode":"pn_demo","unexpected":true}')
    assert setup["publish"] is True and setup["recording"] is True
    assert setup["mode"] == "pn_demo" and "unexpected" not in setup
