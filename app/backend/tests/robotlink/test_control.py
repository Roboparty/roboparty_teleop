"""Unit tests for B4 whitelisted SSH Trigger robot controls and safety preemption."""

from __future__ import annotations

import asyncio
import json
import subprocess

from rp_app.config import RobotConfig
from rp_app.robotlink.control import RobotTriggerClient, parse_trigger_reply


def test_parse_trigger_reply_filters_noise_and_validates_shape() -> None:
    noisy = (
        "Warning: FastDDS profile loaded\n"
        '{"not_ours": true}\n'
        '{"rp_app_control": 1, "service": "/init_motors", "ok": true, "success": true, "message": "enabled"}\n'
    )
    parsed = parse_trigger_reply(noisy, expected_service="/init_motors")
    assert parsed is not None
    assert parsed["success"] is True

    assert parse_trigger_reply(noisy, expected_service="/reset_joints") is None
    assert parse_trigger_reply('{"rp_app_control": 1, "service": "/init_motors", "ok": "yes"}') is None


async def test_enable_skips_hand_resets_when_init_motors_fails() -> None:
    calls: list[str] = []

    def fake_runner(argv: list[str], _timeout: float) -> tuple[int, str]:
        cmd = argv[-1]
        calls.append(cmd)
        return 0, json.dumps(
            {"rp_app_control": 1, "service": "/init_motors", "ok": True, "success": False, "message": "motor fault"}
        )

    client = RobotTriggerClient(RobotConfig(), runner=fake_runner)
    outcome = await client.execute("enable")
    assert outcome.status == "failed"
    assert len(calls) == 1
    assert [s.status for s in outcome.steps] == ["failed", "skipped", "skipped"]


async def test_stop_inference_preempts_remaining_enable_steps() -> None:
    first_step_started = asyncio.Event()
    allow_first_step_finish = asyncio.Event()
    loop = asyncio.get_running_loop()
    invoked: list[str] = []

    def fake_runner(argv: list[str], _timeout: float) -> tuple[int, str]:
        remote = argv[-1]
        for svc in ("/init_motors", "/dexhand_left/reset", "/dexhand_right/reset", "/stop_inference"):
            if svc in remote:
                invoked.append(svc)
                if svc == "/init_motors":
                    loop.call_soon_threadsafe(first_step_started.set)
                    asyncio.run_coroutine_threadsafe(allow_first_step_finish.wait(), loop).result(timeout=5)
                return 0, json.dumps({"rp_app_control": 1, "service": svc, "ok": True, "success": True, "message": "ok"})
        raise AssertionError(f"Unexpected remote command: {remote}")

    client = RobotTriggerClient(RobotConfig(), runner=fake_runner)
    enable_task = asyncio.create_task(client.execute("enable"))
    await first_step_started.wait()

    # stop_inference runs on an independent channel and increments epoch immediately.
    stop_outcome = await client.execute("stop_inference")
    assert stop_outcome.status == "succeeded"

    allow_first_step_finish.set()
    enable_outcome = await enable_task

    assert enable_outcome.status == "failed"
    assert [s.status for s in enable_outcome.steps] == ["succeeded", "skipped", "skipped"]
    assert "/dexhand_left/reset" not in invoked
    assert "/dexhand_right/reset" not in invoked


async def test_timeout_reports_unknown_without_retry() -> None:
    calls = 0

    def timeout_runner(argv: list[str], timeout: float) -> tuple[int, str]:
        nonlocal calls
        calls += 1
        raise subprocess.TimeoutExpired(argv, timeout)

    client = RobotTriggerClient(RobotConfig(), runner=timeout_runner)
    outcome = await client.execute("reset")
    assert calls == 1
    assert outcome.status == "unknown"
    assert "结果待确认" in outcome.message
