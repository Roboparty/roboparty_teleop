"""Input loss must take precedence over suggestions to publish or follow."""
import json

import pytest

from test_frontend_settings import run_node, section


@pytest.mark.parametrize("publish", [False, True])
@pytest.mark.parametrize("missing", ["body", "left", "right", "all"])
def test_missing_input_does_not_suggest_motion(publish, missing):
    lanes = {key: {"health": "live", "reason": "waiting for A"}
             for key in ("body", "left", "right")}
    for key in lanes:
        if missing in (key, "all"):
            lanes[key]["health"] = "stale"
    run = {"options": {"source": "pico", "recording": False},
           "teleop": {"mode": "follow", "publish": publish, "lanes": lanes,
                      "recording": {"state": "idle", "session": None}}}
    result = run_node(
        "const flowFor = () => ({followed: {}}); const saveFlow = () => {};\n"
        + section("function nextAction", "function renderNext")
        + f"\nconsole.log(JSON.stringify(nextAction({json.dumps(run)})));"
    )
    assert result[0] == "bad"
    assert result[1] is None
    assert "暂无有效数据" in result[2]
    assert "打开发布" not in result[2]


def test_live_input_keeps_publish_guidance_without_motion_guarantee():
    run = {"options": {"source": "pico", "recording": False},
           "teleop": {"mode": "stand", "publish": False,
                      "lanes": {key: {"health": "live", "reason": "E off"}
                                for key in ("body", "left", "right")},
                      "recording": {"state": "idle", "session": None}}}
    result = run_node(
        "const flowFor = () => ({followed: {}}); const saveFlow = () => {};\n"
        + section("function nextAction", "function renderNext")
        + f"\nconsole.log(JSON.stringify(nextAction({json.dumps(run)})));"
    )
    assert result[1] == "publish"
    assert "机器人不会动" not in result[2]
    assert "不等于电机失能" in result[2]
