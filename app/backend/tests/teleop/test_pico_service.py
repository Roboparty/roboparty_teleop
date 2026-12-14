"""PicoPcServiceManager: environment, PC server IP selection, and process supervision."""

from __future__ import annotations

from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from rp_app.teleop.pico_service import (
    PicoPcServiceManager,
    build_pico_service_env,
    detect_pc_server_ips,
    find_running_pico_service_pids,
)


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
