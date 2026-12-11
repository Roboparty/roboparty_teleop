"""Tests for XRoboToolkit PC Service detection, auto-start on PICO select, and manual commands."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from rp_app.config import load_config
from rp_app.gateway import runtime as gateway_runtime
from rp_app.gateway import AppRuntime, create_app
from rp_app.robotlink import RecordingStatusFact
from rp_app.teleop import MockPicoPcServiceManager
from rp_app.teleop.pico_service import (
    PicoPcServiceManager,
    build_pico_service_env,
    detect_pc_server_ips,
    find_running_pico_service_pids,
)
from rp_app.workflow.engine import ConfirmRequiredError, WorkflowError


def _claim_headers(client: TestClient, client_id: str = "cli-pico") -> dict[str, str]:
    headers = {"X-RP-Client-Id": client_id}
    res = client.post("/api/v1/operator/claim", headers=headers)
    assert res.status_code == 200
    return headers


def _device_check(client: TestClient) -> dict:
    return next(check for check in client.get("/api/v1/state").json()["capture"]["checks"] if check["id"] == "device")


def test_build_pico_service_env_mirrors_run_service_script(tmp_path: Path) -> None:
    svc_dir = tmp_path / "roboticsservice"
    env = build_pico_service_env(svc_dir, base_env={"LD_LIBRARY_PATH": "/existing/lib"})
    assert env["LD_LIBRARY_PATH"].split(":") == [
        "/existing/lib",
        str(svc_dir),
        str(svc_dir / "lib"),
        str(svc_dir / "SDK" / "x64"),
    ]
    assert env["QT_PLUGIN_PATH"].startswith(f"{svc_dir}/plugins/")
    assert env["QT_QML_PATH"].startswith(f"{svc_dir}/qml/")


@pytest.mark.parametrize("preferred_ip", ["", "172.20.0.10", "192.168.137.60", "192.168.31.99"])
def test_pc_server_ips_exclude_robot_subnet_and_prefer_lan(
    monkeypatch: pytest.MonkeyPatch, preferred_ip: str,
) -> None:
    def mock_ip(args, **kwargs):
        if args[3:] == ["addr", "show", "up"]:
            return SimpleNamespace(returncode=0, stdout="""
1: lo    inet 127.0.0.1/8 scope host lo
2: enp2s0    inet 192.168.137.10/25 scope global enp2s0
3: enp3s0    inet 192.168.137.60/32 scope global enp3s0
4: wlp4s0    inet 192.168.137.180/25 scope global wlp4s0
5: enp5s0    inet 172.20.0.10/24 scope global enp5s0
6: wlan0    inet 192.168.31.10/24 scope global wlan0
7: wlan1    inet 192.168.31.20/24 scope global wlan1
8: wlan2    inet 192.168.31.30/24 scope global wlan2
9: eth0    inet 10.42.0.101/24 scope global eth0
10: eth1    inet 198.18.0.1/24 scope global eth1
11: docker0    inet 172.17.0.1/16 scope global docker0
12: veth1@if9    inet 172.17.0.2/16 scope global veth1
13: wg0    inet 10.13.0.2/24 scope global wg0
14: eth2    inet 169.254.0.1/16 scope link eth2
15: eth3    inet 192.168.31.20/24 scope global eth3
""")
        assert args[3:] == ["route", "show", "default"]
        return SimpleNamespace(returncode=0, stdout="""
default via 172.20.0.1 dev enp5s0 metric 50
default via 192.168.31.1 dev wlan2 metric 100 linkdown
default via 192.168.31.1 dev wlan1 metric 200
default via 192.168.31.1 dev wlan0 metric 600
""")

    monkeypatch.setattr(subprocess, "run", mock_ip)
    ips = detect_pc_server_ips("192.168.137.50", preferred_ip)
    expected = ("192.168.31.20", "192.168.31.10", "192.168.31.30", "192.168.137.180", "172.20.0.10")
    if preferred_ip == "172.20.0.10":
        expected = (expected[-1], *expected[:-1])
    assert ips == expected


def test_pc_server_ips_fall_back_when_default_routes_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def mock_ip(args, **kwargs):
        if args[3] == "route":
            raise subprocess.TimeoutExpired(args, timeout=2)
        return SimpleNamespace(returncode=0, stdout="""
1: eth0    inet 192.168.137.10/32 scope global eth0
2: eth1    inet 192.168.200.100/24 scope global eth1
3: eth2    inet 192.168.200.9/24 scope global eth2
""")

    monkeypatch.setattr(subprocess, "run", mock_ip)
    assert detect_pc_server_ips() == ("192.168.200.9", "192.168.200.100")


def test_pc_server_preference_is_read_from_runtime_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RP_PICO_PC_SERVER_IP", " 192.168.20.44 ")
    assert load_config(mock_mode=False, data_dir=tmp_path).pico_pc_server_ip == "192.168.20.44"


@pytest.mark.asyncio
async def test_manager_reports_not_installed_when_binary_missing(tmp_path: Path) -> None:
    mgr = PicoPcServiceManager(
        tmp_path / "missing_roboticsservice",
        tmp_path / "logs",
        pid_finder=lambda: (),
        ip_finder=lambda: ("10.43.21.46",),
        startup_verify_s=0.0,
    )
    fact = await mgr.ensure_running()
    assert fact.installed is False
    assert fact.state == "not_installed"
    assert fact.pc_server_ips == ("10.43.21.46",)


@pytest.mark.asyncio
async def test_manager_reuses_existing_external_instance_without_spawning(tmp_path: Path) -> None:
    svc_dir = tmp_path / "roboticsservice"
    svc_dir.mkdir()
    (svc_dir / "RoboticsServiceProcess").write_bytes(b"")

    spawned: list[list[str]] = []

    def fake_launcher(argv: list[str], cwd: Path, env: dict[str, str], log_path: Path):
        spawned.append(argv)
        return SimpleNamespace(pid=99999, poll=lambda: None)

    mgr = PicoPcServiceManager(
        svc_dir,
        tmp_path / "logs",
        pid_finder=lambda: (12345,),
        ip_finder=lambda: ("10.43.21.46",),
        launcher=fake_launcher,  # type: ignore[arg-type]
        startup_verify_s=0.0,
    )
    fact = await mgr.ensure_running()
    assert fact.state == "running"
    assert fact.managed_by_app is False
    assert fact.pids == (12345,)
    assert spawned == []


@pytest.mark.asyncio
async def test_manager_starts_process_and_detects_early_crash(tmp_path: Path) -> None:
    svc_dir = tmp_path / "roboticsservice"
    svc_dir.mkdir()
    binary = svc_dir / "RoboticsServiceProcess"
    binary.write_bytes(b"")

    # 1. Successful start
    running_pids: list[int] = []

    def ok_launcher(argv: list[str], cwd: Path, env: dict[str, str], log_path: Path):
        assert argv == [str(binary)]
        assert cwd == svc_dir
        assert str(svc_dir / "lib") in env["LD_LIBRARY_PATH"]
        log_path.write_text("started ok\n", encoding="utf-8")
        running_pids.append(54321)
        return SimpleNamespace(pid=54321, poll=lambda: None)

    mgr_ok = PicoPcServiceManager(
        svc_dir,
        tmp_path / "logs",
        pid_finder=lambda: tuple(running_pids),
        ip_finder=lambda: ("10.43.21.46",),
        launcher=ok_launcher,  # type: ignore[arg-type]
        startup_verify_s=0.05,
    )
    fact_ok = await mgr_ok.ensure_running()
    assert fact_ok.state == "running"
    assert fact_ok.managed_by_app is True
    assert fact_ok.pids == (54321,)
    assert fact_ok.log_path is not None

    # 2. Early exit -> failed with log tail
    def crash_launcher(argv: list[str], cwd: Path, env: dict[str, str], log_path: Path):
        log_path.write_text("fatal: address already in use\n", encoding="utf-8")
        return SimpleNamespace(pid=54322, poll=lambda: 1)

    mgr_fail = PicoPcServiceManager(
        svc_dir,
        tmp_path / "logs",
        pid_finder=lambda: (),
        ip_finder=lambda: ("10.43.21.46",),
        launcher=crash_launcher,  # type: ignore[arg-type]
        startup_verify_s=0.05,
    )
    fact_fail = await mgr_fail.ensure_running()
    assert fact_fail.state == "failed"
    assert "address already in use" in fact_fail.message
    assert fact_fail.managed_by_app is False


def test_select_pico_auto_starts_pc_service_and_exposes_status_in_checklist(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    app = create_app(cfg, fast_mock=True)
    with TestClient(app) as client:
        headers = _claim_headers(client)
        rt: AppRuntime = app.state.runtime
        assert isinstance(rt.pico_service, MockPicoPcServiceManager)
        assert rt.pico_service.current_fact().state == "stopped"

        # Selecting PN-Link must not start PC Service or attach pico_service to checklist.
        res = client.post("/api/v1/commands/select_device", headers=headers, json={"args": {"device": "pnlink"}})
        assert res.status_code == 200
        assert rt.pico_service.start_calls == 0
        snap = client.get("/api/v1/state").json()
        dev_item = next(c for c in snap["capture"]["checks"] if c["id"] == "device")
        assert dev_item.get("pico_service") is None

        # Selecting PICO auto-starts PC Service and exposes pico_service in checklist.
        res = client.post("/api/v1/commands/select_device", headers=headers, json={"args": {"device": "pico"}})
        assert res.status_code == 200
        assert rt.pico_service.start_calls == 1
        snap = client.get("/api/v1/state").json()
        dev_item = next(c for c in snap["capture"]["checks"] if c["id"] == "device")
        assert dev_item["device_select"]["value"] == "pico"
        assert dev_item["pico_service"]["state"] == "running"
        assert dev_item["pico_service"]["managed_by_app"] is True
        assert dev_item["pico_service"]["pc_server_ips"] == ["192.168.31.100"]

        # Manual check command works.
        res = client.post("/api/v1/commands/pico_service_check", headers=headers, json={})
        assert res.status_code == 200
        assert res.json()["data"]["state"] == "running"


def test_select_pico_failure_surfaces_retry_and_manual_start_recovers_teleop(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=True, data_dir=tmp_path)
    rt = AppRuntime(cfg, fast_mock=True)
    mock_pico = MockPicoPcServiceManager(cfg.pico_service_dir, fail_start=True)
    rt.pico_service = mock_pico
    assert rt.workflow is not None
    rt.workflow.pico_service = mock_pico

    app = create_app(cfg, runtime=rt)
    with TestClient(app) as client:
        headers = _claim_headers(client)

        # Select PICO while PC Service fails -> 500, but PICO stays selected with pico_service panel visible.
        res = client.post("/api/v1/commands/select_device", headers=headers, json={"args": {"device": "pico"}})
        assert res.status_code == 500
        assert res.json()["code"] == "PICO_SERVICE_FAILED"

        snap = client.get("/api/v1/state").json()
        dev_item = next(c for c in snap["capture"]["checks"] if c["id"] == "device")
        assert dev_item["device_select"]["value"] == "pico"
        assert dev_item["device_select"]["state"] == "failed"
        assert dev_item["pico_service"]["state"] == "failed"
        assert dev_item["pico_service"]["can_start"] is True

        # Fix PC Service and click manual retry -> starts PC Service AND retries PICO teleop.
        mock_pico._fail_start = False
        res = client.post("/api/v1/commands/pico_service_start", headers=headers, json={})
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "confirmed"
        assert body["data"]["state"] == "running"
        assert body["data"]["teleop_retried"] is True

        snap = client.get("/api/v1/state").json()
        dev_item = next(c for c in snap["capture"]["checks"] if c["id"] == "device")
        assert dev_item["pico_service"]["state"] == "running"
        assert dev_item["device_select"]["state"] == "connected"


@pytest.mark.asyncio
async def test_manager_can_retry_after_log_directory_creation_fails(tmp_path: Path) -> None:
    binary = tmp_path / "RoboticsServiceProcess"
    binary.touch()
    log_dir = tmp_path / "logs"
    log_dir.touch()
    mgr = PicoPcServiceManager(
        tmp_path, log_dir, pid_finder=lambda: (), ip_finder=lambda: (), startup_verify_s=0,
        launcher=lambda *_: SimpleNamespace(pid=54321, poll=lambda: None),
    )
    failed = await mgr.ensure_running()
    assert failed.state == "failed"
    assert str(log_dir) in failed.message
    assert mgr.current_fact() == failed

    log_dir.unlink()
    assert (await mgr.ensure_running()).state == "running"


@pytest.mark.asyncio
async def test_manager_detects_and_restarts_a_real_local_child(tmp_path: Path) -> None:
    binary = tmp_path / "RoboticsServiceProcess"
    binary.write_text('#!/bin/bash\nexec -a "$0" /bin/sleep 30\n', encoding="utf-8")
    binary.chmod(0o700)
    children: list[subprocess.Popen] = []

    def launch(argv, cwd, env, log_path):
        with log_path.open("ab") as log:
            child = subprocess.Popen(argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
        children.append(child)
        return child

    def test_pids() -> tuple[int, ...]:
        launched = {child.pid for child in children}
        return tuple(pid for pid in find_running_pico_service_pids() if pid in launched)

    mgr = PicoPcServiceManager(
        tmp_path, tmp_path / "logs", pid_finder=test_pids, ip_finder=lambda: (),
        startup_verify_s=0.05, launcher=launch,
    )
    try:
        first = await mgr.ensure_running()
        assert first.state == "running"
        assert (await mgr.check()).pids == first.pids
        children[0].terminate()
        children[0].wait(timeout=2)
        assert (await mgr.check()).state == "stopped"

        restarted = await mgr.ensure_running()
        assert restarted.state == "running"
        assert restarted.pids != first.pids
        assert (await mgr.check()).pids == restarted.pids
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=2)


@pytest.mark.parametrize("retry_command", ["pico_service_start", "select_device"])
def test_select_pico_recovers_after_service_probe_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry_command: str,
) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    rt = app.state.runtime

    async def failed_probe():
        raise PermissionError("mock probe failed")

    with TestClient(app) as client:
        headers = _claim_headers(client)
        select_args = {"args": {"device": "pico"}}
        with monkeypatch.context() as patch:
            patch.setattr(rt.pico_service, "ensure_running", failed_probe)
            failed = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert failed.status_code == 500
        assert failed.json()["code"] == "PICO_SERVICE_FAILED"
        assert "mock probe failed" in failed.json()["problem"]
        device = _device_check(client)
        assert device["device_select"]["state"] == "failed"
        assert device["pico_service"]["can_start"] is True
        assert not device["pico_service"]["busy"]
        assert rt.teleop.run_id is None

        args = select_args if retry_command == "select_device" else {}
        retry = client.post(f"/api/v1/commands/{retry_command}", headers=headers, json=args)
        assert retry.status_code == 200
        assert retry.json()["status"] == "confirmed"
        assert rt.teleop.run_id is not None
        assert _device_check(client)["device_select"]["state"] == "connected"


def test_reselect_pico_repairs_stale_service_status_without_restarting_teleop(tmp_path: Path) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    rt = app.state.runtime
    with TestClient(app) as client:
        headers = _claim_headers(client)
        select_args = {"args": {"device": "pico"}}
        assert client.post("/api/v1/commands/select_device", headers=headers, json=select_args).status_code == 200
        initial_run_id = rt.teleop.run_id
        rt.pico_service._state = "stopped"
        assert rt.pico_service.current_fact().state == "running"

        rt.pico_service._fail_start = True
        failed = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert failed.status_code == 500
        assert failed.json()["code"] == "PICO_SERVICE_FAILED"
        assert _device_check(client)["pass"] is False
        assert rt.teleop.run_id == initial_run_id

        rt.pico_service._fail_start = False
        retry = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert retry.status_code == 200
        assert _device_check(client)["pico_service"]["state"] == "running"
        assert rt.teleop.run_id == initial_run_id


def test_pico_manual_retry_reports_teleop_failure_after_service_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    rt = app.state.runtime

    async def fail_teleop_start(**_kwargs):
        rt.teleop.status = "starting"
        raise PermissionError("mock teleop log could not be opened")

    with TestClient(app) as client:
        headers = _claim_headers(client)
        select_args = {"args": {"device": "pico"}}
        rt.pico_service._fail_start = True
        assert client.post("/api/v1/commands/select_device", headers=headers, json=select_args).status_code == 500
        rt.pico_service._fail_start = False
        with monkeypatch.context() as patch:
            patch.setattr(rt.teleop, "start", fail_teleop_start)
            failed = client.post("/api/v1/commands/pico_service_start", headers=headers, json={}).json()
        assert failed["status"] == "failed"
        assert failed["data"]["state"] == "running"
        assert failed["data"]["teleop_retried"] is True
        assert failed["error"]["code"] == "TELEOP_START_FAILED"
        assert "mock teleop log" in failed["error"]["problem"]
        assert _device_check(client)["device_select"]["state"] == "failed"

        retry = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert retry.status_code == 200
        assert _device_check(client)["device_select"]["state"] == "connected"


def test_pico_batch_restart_checks_service_before_opening_batch(tmp_path: Path) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    rt = app.state.runtime
    with TestClient(app) as client:
        headers = _claim_headers(client)
        select_args = {"args": {"device": "pico"}}
        assert client.post("/api/v1/commands/select_device", headers=headers, json=select_args).status_code == 200
        assert client.post("/api/v1/commands/trial_select", headers=headers, json={}).status_code == 200
        initial_run_id = rt.teleop.run_id
        rt.pico_service._state = "stopped"
        rt.pico_service._fail_start = True

        failed = client.post("/api/v1/commands/batch_start", headers=headers, json={})
        assert failed.status_code == 500
        assert failed.json()["code"] == "PICO_SERVICE_FAILED"
        assert client.get("/api/v1/state").json()["capture"]["batch"]["state"] == "draft"
        assert rt.teleop.run_id == initial_run_id

        rt.pico_service._fail_start = False
        retry = client.post("/api/v1/commands/batch_start", headers=headers, json={})
        assert retry.status_code == 200
        assert retry.json()["data"]["state"] == "open"
        assert rt.teleop.run_id != initial_run_id
        assert _device_check(client)["pico_service"]["state"] == "running"


@pytest.mark.asyncio
async def test_running_service_exit_is_published_without_operator_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway_runtime, "PICO_SERVICE_POLL_S", 0.01)
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    await rt.start()
    try:
        await rt.workflow.execute_command("select_device", {"device": "pico"})
        queue, _ = rt.hub.subscribe("monitor-client")
        rt.pico_service._state = "stopped"

        async def wait_for_service_exit():
            while True:
                message = await queue.get()
                if message.get("topic") != "capture":
                    continue
                device = next(check for check in message["data"]["checks"] if check["id"] == "device")
                if device["pico_service"]["state"] == "stopped":
                    return device

        device = await asyncio.wait_for(wait_for_service_exit(), 2)
        assert device["device_select"]["state"] == "connected"
        assert device["pass"] is False
        assert device["pico_service"]["can_start"] is True
    finally:
        await rt.stop()


@pytest.mark.parametrize("orphan_during_start", [False, True])
def test_pico_start_cannot_bypass_orphan_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orphan_during_start: bool,
) -> None:
    app = create_app(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    rt = app.state.runtime
    assert rt.workflow is not None

    def start_orphan() -> None:
        rt.robot.status = RecordingStatusFact(
            state="recording", session_id="foreign-session", request_id="foreign-request",
            received_mono=time.monotonic(), probe_available=True,
        )
        rt.workflow.on_robot_status(rt.robot.status)

    ensure_running = rt.pico_service.ensure_running

    async def start_service_and_orphan():
        fact = await ensure_running()
        start_orphan()
        return fact

    with TestClient(app) as client:
        headers = _claim_headers(client)
        select_args = {"args": {"device": "pico"}}
        rt.pico_service._fail_start = True
        assert client.post("/api/v1/commands/select_device", headers=headers, json=select_args).status_code == 500
        rt.pico_service._fail_start = False

        with monkeypatch.context() as patch:
            if orphan_during_start:
                patch.setattr(rt.pico_service, "ensure_running", start_service_and_orphan)
            else:
                start_orphan()
            retry = client.post("/api/v1/commands/pico_service_start", headers=headers, json={})

        assert retry.status_code == 200
        assert retry.json()["data"]["state"] == "running"
        assert retry.json()["data"]["teleop_retried"] is False
        assert rt.teleop.run_id is None

        select = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert select.status_code == 409
        confirm = select.json()["confirm"]
        assert confirm["code"] == "ORPHAN_RECORDING"
        assert confirm["resolve_cmd"] == "orphan_stop"
        stop = client.post("/api/v1/commands/orphan_stop", headers=headers, json={"confirm_token": confirm["token"]})
        assert stop.status_code == 200
        select = client.post("/api/v1/commands/select_device", headers=headers, json=select_args)
        assert select.status_code == 200
        assert _device_check(client)["device_select"]["state"] == "connected"


@pytest.mark.asyncio
async def test_select_pico_rechecks_orphan_after_awaiting_service_and_blocks_concurrent_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt = AppRuntime(load_config(mock_mode=True, data_dir=tmp_path), fast_mock=True)
    assert rt.workflow is not None
    ensure_running = rt.pico_service.ensure_running
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_start():
        entered.set()
        await release.wait()
        return await ensure_running()

    monkeypatch.setattr(rt.pico_service, "ensure_running", delayed_start)
    await rt.start()
    select = asyncio.create_task(rt.workflow.execute_command("select_device", {"device": "pico"}))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        for command, args in (
            ("select_device", {"device": "pico"}),
            ("select_device", {"device": "pnlink"}),
            ("batch_start", {}),
            ("exit_teleop", {}),
            ("pico_service_start", {}),
            ("pico_service_check", {}),
        ):
            with pytest.raises(WorkflowError) as blocked:
                await rt.workflow.execute_command(command, args)
            assert blocked.value.detail.code == "BUSY"

        rt.robot.status = RecordingStatusFact(
            state="recording", session_id="foreign-session", request_id="foreign-request",
            received_mono=time.monotonic(), probe_available=True,
        )
        rt.workflow.on_robot_status(rt.robot.status)
        release.set()
        with pytest.raises(ConfirmRequiredError) as confirmed:
            await asyncio.wait_for(select, 2)
        assert confirmed.value.prompt.code == "ORPHAN_RECORDING"
        assert rt.pico_service.current_fact().state == "running"
        assert rt.teleop.run_id is None
    finally:
        release.set()
        await asyncio.gather(select, return_exceptions=True)
        await rt.stop()
