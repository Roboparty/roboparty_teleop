"""Robot-control buttons are derived from, and stay consistent with, the command guard."""

from __future__ import annotations

from rp_app.gateway import AppRuntime
from rp_app.robotlink import CONTROL_BY_ID
from rp_app.workflow.queries import build_robot_control_buttons


async def test_robot_control_buttons_follow_the_command_guard(started_runtime: AppRuntime) -> None:
    engine = started_runtime.workflow
    await engine.execute_command("select_robot_mode", {"mode": "web"})

    def assert_consistent() -> None:
        for button in build_robot_control_buttons(engine):
            blocked = engine.guards.robot_control_block(CONTROL_BY_ID[button.action])
            assert button.enabled is (blocked is None)
            assert button.reason == (blocked.detail.problem if blocked else None)

    assert_consistent()
    engine.state.recording.seg = object()  # an unsettled segment blocks normal controls
    try:
        assert_consistent()
        buttons = {b.action: b for b in build_robot_control_buttons(engine)}
        assert buttons["reset"].enabled is False
        assert buttons["stop_inference"].enabled is True
    finally:
        engine.state.recording.seg = None
