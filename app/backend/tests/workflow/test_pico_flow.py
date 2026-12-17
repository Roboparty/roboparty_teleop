"""PICO device selection: PC Service auto-start, failure recovery, and orphan-recording guards."""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient
import pytest

from rp_app.config import AppConfig
from rp_app.gateway import AppRuntime, create_app
from rp_app.gateway import runtime as gateway_runtime
from rp_app.teleop import MockPicoPcServiceManager
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError
from support.api import Api
from support.robot import foreign_recording, publish_status
from support.runtime import install

PICO = {"device": "pico"}


def test_select_pico_auto_starts_pc_service_and_exposes_status_in_checklist(api: Api) -> None:
    pico_service = api.runtime.pico_service
    assert isinstance(pico_service, MockPicoPcServiceManager)
    assert pico_service.current_fact().state == "stopped"

    # Selecting PN-Link must not start PC Service or attach pico_service to checklist.
    api.ok("select_device", {"device": "pnlink"})
    assert pico_service.start_calls == 0
    assert api.check("device").get("pico_service") is None

    # Selecting PICO auto-starts PC Service and exposes pico_service in checklist.
    api.ok("select_device", PICO)
    assert pico_service.start_calls == 1
    device = api.check("device")
    assert device["device_select"]["value"] == "pico"
    assert device["pico_service"]["state"] == "running"
    assert device["pico_service"]["managed_by_app"] is True
    assert device["pico_service"]["pc_server_ips"] == ["192.168.31.100"]

    # Manual check command works.
    assert api.ok("pico_service_check")["data"]["state"] == "running"


def test_select_pico_failure_surfaces_retry_and_manual_start_recovers_teleop(mock_cfg: AppConfig) -> None:
    rt = AppRuntime(mock_cfg, fast_mock=True)
    mock_pico = MockPicoPcServiceManager(mock_cfg.pico_service_dir, fail_start=True)
    install(rt, pico_service=mock_pico)

    with TestClient(create_app(mock_cfg, runtime=rt)) as client:
        api = Api(client)
        assert api.login().status_code == 200
        assert api.claim().status_code == 200

        # Select PICO while PC Service fails -> 500, but PICO stays selected with pico_service panel visible.
        assert api.rejected("select_device", PICO, status=500)["code"] == "PICO_SERVICE_FAILED"
        device = api.check("device")
        assert device["device_select"]["value"] == "pico"
        assert device["device_select"]["state"] == "failed"
        assert device["pico_service"]["state"] == "failed"
        assert device["pico_service"]["can_start"] is True

        # Fix PC Service and click manual retry -> starts PC Service AND retries PICO teleop.
        mock_pico._fail_start = False
        body = api.ok("pico_service_start")
        assert body["status"] == "confirmed"
        assert body["data"]["state"] == "running"
        assert body["data"]["teleop_retried"] is True

        device = api.check("device")
        assert device["pico_service"]["state"] == "running"
        assert device["device_select"]["state"] == "connected"


@pytest.mark.parametrize("retry_command", ["pico_service_start", "select_device"])
def test_select_pico_recovers_after_service_probe_raises(
    api: Api, monkeypatch: pytest.MonkeyPatch, retry_command: str,
) -> None:
    rt = api.runtime

    async def failed_probe():
        raise PermissionError("mock probe failed")

    with monkeypatch.context() as patch:
        patch.setattr(rt.pico_service, "ensure_running", failed_probe)
        failed = api.rejected("select_device", PICO, status=500)
    assert failed["code"] == "PICO_SERVICE_FAILED"
    assert "mock probe failed" in failed["problem"]
    device = api.check("device")
    assert device["device_select"]["state"] == "failed"
    assert device["pico_service"]["can_start"] is True
    assert not device["pico_service"]["busy"]
    assert rt.teleop.run_id is None

    retry = api.ok(retry_command, PICO if retry_command == "select_device" else None)
    assert retry["status"] == "confirmed"
    assert rt.teleop.run_id is not None
    assert api.check("device")["device_select"]["state"] == "connected"


def test_reselect_pico_repairs_stale_service_status_without_restarting_teleop(api: Api) -> None:
    rt = api.runtime
    api.ok("select_device", PICO)
    initial_run_id = rt.teleop.run_id
    rt.pico_service._state = "stopped"
    assert rt.pico_service.current_fact().state == "running"

    rt.pico_service._fail_start = True
    assert api.rejected("select_device", PICO, status=500)["code"] == "PICO_SERVICE_FAILED"
    assert api.check("device")["pass"] is False
    assert rt.teleop.run_id == initial_run_id

    rt.pico_service._fail_start = False
    api.ok("select_device", PICO)
    assert api.check("device")["pico_service"]["state"] == "running"
    assert rt.teleop.run_id == initial_run_id


def test_pico_manual_retry_reports_teleop_failure_after_service_starts(
    api: Api, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt = api.runtime

    async def fail_teleop_start(**_kwargs):
        rt.teleop.status = "starting"
        raise PermissionError("mock teleop log could not be opened")

    rt.pico_service._fail_start = True
    api.rejected("select_device", PICO, status=500)
    rt.pico_service._fail_start = False
    with monkeypatch.context() as patch:
        patch.setattr(rt.teleop, "start", fail_teleop_start)
        failed = api.post("pico_service_start").json()
    assert failed["status"] == "failed"
    assert failed["data"]["state"] == "running"
    assert failed["data"]["teleop_retried"] is True
    assert failed["error"]["code"] == "TELEOP_START_FAILED"
    assert "mock teleop log" in failed["error"]["problem"]
    assert api.check("device")["device_select"]["state"] == "failed"

    api.ok("select_device", PICO)
    assert api.check("device")["device_select"]["state"] == "connected"


def test_pico_batch_restart_checks_service_before_opening_batch(api: Api) -> None:
    rt = api.runtime
    api.ok("select_device", PICO)
    api.ok("trial_select")
    initial_run_id = rt.teleop.run_id
    rt.pico_service._state = "stopped"
    rt.pico_service._fail_start = True

    assert api.rejected("batch_start", status=500)["code"] == "PICO_SERVICE_FAILED"
    assert api.capture()["batch"]["state"] == "draft"
    assert rt.teleop.run_id == initial_run_id

    rt.pico_service._fail_start = False
    assert api.ok("batch_start")["data"]["state"] == "open"
    assert rt.teleop.run_id != initial_run_id
    assert api.check("device")["pico_service"]["state"] == "running"


async def test_running_service_exit_is_published_without_operator_action(
    runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway_runtime, "PICO_SERVICE_POLL_S", 0.01)
    await runtime.start()
    await runtime.workflow.execute_command("select_device", PICO)
    queue, _ = runtime.hub.subscribe("monitor-client")
    runtime.pico_service._state = "stopped"

    async def wait_for_service_exit():
        while True:
            message = await queue.get()
            if message.get("topic") != "capture":
                continue
            device = next(item for item in message["data"]["checks"] if item["id"] == "device")
            if device["pico_service"]["state"] == "stopped":
                return device

    device = await asyncio.wait_for(wait_for_service_exit(), 2)
    assert device["device_select"]["state"] == "connected"
    assert device["pass"] is False
    assert device["pico_service"]["can_start"] is True


@pytest.mark.parametrize("orphan_during_start", [False, True])
def test_pico_start_cannot_bypass_orphan_resolution(
    api: Api, monkeypatch: pytest.MonkeyPatch, orphan_during_start: bool,
) -> None:
    rt = api.runtime
    ensure_running = rt.pico_service.ensure_running

    async def start_service_and_orphan():
        fact = await ensure_running()
        publish_status(rt, foreign_recording())
        return fact

    rt.pico_service._fail_start = True
    api.rejected("select_device", PICO, status=500)
    rt.pico_service._fail_start = False

    with monkeypatch.context() as patch:
        if orphan_during_start:
            patch.setattr(rt.pico_service, "ensure_running", start_service_and_orphan)
        else:
            publish_status(rt, foreign_recording())
        retry = api.ok("pico_service_start")

    assert retry["data"]["state"] == "running"
    assert retry["data"]["teleop_retried"] is False
    assert rt.teleop.run_id is None

    confirm = api.rejected("select_device", PICO)["confirm"]
    assert confirm["code"] == "ORPHAN_RECORDING"
    assert confirm["resolve_cmd"] == "orphan_stop"
    api.ok("orphan_stop", confirm_token=confirm["token"])
    api.ok("select_device", PICO)
    assert api.check("device")["device_select"]["state"] == "connected"


async def test_select_pico_rechecks_orphan_after_awaiting_service_and_blocks_concurrent_requests(
    runtime: AppRuntime, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_running = runtime.pico_service.ensure_running
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_start():
        entered.set()
        await release.wait()
        return await ensure_running()

    monkeypatch.setattr(runtime.pico_service, "ensure_running", delayed_start)
    await runtime.start()
    select = asyncio.create_task(runtime.workflow.execute_command("select_device", PICO))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        for command, args in (
            ("select_device", PICO),
            ("select_device", {"device": "pnlink"}),
            ("batch_start", {}),
            ("exit_teleop", {}),
            ("pico_service_start", {}),
            ("pico_service_check", {}),
        ):
            with pytest.raises(WorkflowError) as blocked:
                await runtime.workflow.execute_command(command, args)
            assert blocked.value.detail.code == "BUSY"

        publish_status(runtime, foreign_recording())
        release.set()
        with pytest.raises(ConfirmRequiredError) as confirmed:
            await asyncio.wait_for(select, 2)
        assert confirmed.value.prompt.code == "ORPHAN_RECORDING"
        assert runtime.pico_service.current_fact().state == "running"
        assert runtime.teleop.run_id is None
    finally:
        release.set()
        await asyncio.gather(select, return_exceptions=True)
