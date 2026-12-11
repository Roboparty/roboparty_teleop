"""RobotLinkService probe supervision: NIC readiness, carrier flaps, stderr draining, and takeover."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import textwrap
import threading
import time

from rp_app.config import load_config
from rp_app.robotlink import BoardServiceManager, RecordingStatusFact, RobotLinkService
from rp_app.robotlink.probe import local_ip_bindable, nic_carrier_snapshot, read_dds_whitelist_ips
from support.probe import SILENT_PROBE, idle_probe, probe_config, probe_service
from support.robot import BoardShell
from support.waiting import eventually


class NetState:
    """Mutable stand-in for (whitelist IP bindable, NIC carrier snapshot)."""

    def __init__(self, bindable: bool, carrier: str) -> None:
        self.bindable = bindable
        self.carrier = carrier

    def __call__(self) -> tuple[bool, tuple[tuple[str, str], ...]]:
        return self.bindable, (("enp131s0", self.carrier),)


def test_dds_whitelist_and_network_helpers(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=False, data_dir=tmp_path)
    dds_xml = cfg.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
    assert read_dds_whitelist_ips(dds_xml) == ("192.168.137.10",)
    assert read_dds_whitelist_ips(tmp_path / "missing.xml") == ()

    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<not-valid-xml", encoding="utf-8")
    assert read_dds_whitelist_ips(bad_xml) == ()

    assert local_ip_bindable("127.0.0.1") is True
    assert local_ip_bindable("192.0.2.254") is False

    fake_net = tmp_path / "sys_net"
    for nic, changes in (("lo", "0"), ("enp131s0", "12")):
        (fake_net / nic).mkdir(parents=True)
        (fake_net / nic / "carrier_changes").write_text(f"{changes}\n", encoding="utf-8")
    assert nic_carrier_snapshot(fake_net) == (("enp131s0", "12"),)


async def test_probe_respawns_when_whitelist_ip_becomes_ready(tmp_path: Path) -> None:
    net = NetState(bindable=False, carrier="1")
    statuses: list[RecordingStatusFact] = []
    # First probe starts before the NIC is up and never reports; the second streams idle.
    svc, spawned = probe_service(
        probe_config(tmp_path, status_timeout_s=2.0),
        [SILENT_PROBE, idle_probe()],
        on_status=statuses.append,
        net_state=net,
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.1,
        probe_stale_respawn_s=5.0,
    )
    await svc.start()
    try:
        await asyncio.sleep(0.25)
        # While NIC is still down, probe must NOT thrash-respawn.
        assert len(spawned) == 1
        assert svc.current_status().state == "unknown"

        # Simulate robot cable plugged in -> 192.168.137.10 becomes bindable.
        net.bindable, net.carrier = True, "2"
        await eventually(lambda: svc.current_status().state == "idle")
        assert len(spawned) == 2
        assert svc.status.probe_available is True

        # While status is fresh, carrier changes must NOT restart a healthy probe.
        net.carrier = "3"
        await asyncio.sleep(0.25)
        assert len(spawned) == 2
    finally:
        await svc.stop()


async def test_probe_respawns_on_carrier_flap_and_board_check(tmp_path: Path) -> None:
    cfg = probe_config(tmp_path, status_timeout_s=2.0)
    net = NetState(bindable=True, carrier="10")
    svc, spawned = probe_service(
        cfg,
        [SILENT_PROBE, SILENT_PROBE, idle_probe()],
        net_state=net,
        board_service_manager=BoardServiceManager(cfg.robot, command_runner=BoardShell(cfg.robot.sessions)),
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.1,
        probe_stale_respawn_s=30.0,
    )
    await svc.start()
    try:
        await asyncio.sleep(0.15)
        assert len(spawned) == 1

        # 1) Carrier flap while stale triggers respawn #2.
        net.carrier = "12"
        await eventually(lambda: len(spawned) >= 2)
        assert len(spawned) == 2

        # 2) Explicit board check finding running sessions while status is still unknown triggers respawn #3 -> recovers.
        await asyncio.sleep(0.15)
        fact = await svc.check_board_services()
        assert fact.state == "running"
        assert len(spawned) == 3
        await eventually(lambda: svc.current_status().state == "idle")
    finally:
        await svc.stop()


async def test_probe_drains_large_stderr_without_deadlock(tmp_path: Path) -> None:
    # Emit >128 KB to stderr (exceeds Linux 64 KB pipe buffer) before reporting idle on stdout.
    svc, spawned = probe_service(
        probe_config(tmp_path, status_timeout_s=2.0),
        [idle_probe(stderr_lines=4000)],
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.5,
    )
    await svc.start()
    try:
        await eventually(lambda: svc.current_status().state == "idle")
        assert len(spawned) == 1
    finally:
        await svc.stop()


async def test_probe_permanent_unavailable_does_not_respawn_loop(tmp_path: Path) -> None:
    unavailable_probe = textwrap.dedent("""
        import json
        print(json.dumps({"type": "unavailable", "reason": "missing capture_recorder"}), flush=True)
    """)
    svc, spawned = probe_service(
        probe_config(tmp_path),
        [unavailable_probe],
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.05,
    )
    await svc.start()
    try:
        await asyncio.sleep(0.35)
        assert len(spawned) == 1
        assert svc.status.probe_available is False
        assert "missing capture_recorder" in svc.status.probe_error
    finally:
        await svc.stop()


async def test_concurrent_probe_recovery_does_not_kill_replacement(tmp_path: Path) -> None:
    cfg = load_config(mock_mode=False, data_dir=tmp_path)
    svc = RobotLinkService(cfg, lambda _fact: None, net_state_fn=lambda: (True, (("eth0", "2"),)))
    probe = svc.probe
    probe._loop = asyncio.get_running_loop()
    old_proc = subprocess.Popen  # only used as an identity token; no subprocess is launched
    probe._proc = old_proc  # type: ignore[assignment]
    probe._spawn_mono = time.monotonic() - 2
    probe._spawn_net = (True, (("eth0", "1"),))

    terminating = threading.Event()
    release_termination = threading.Event()
    starts: list[int] = []
    replacement = object()

    def terminate(_proc) -> None:
        terminating.set()
        release_termination.wait(timeout=2)

    def spawn() -> None:
        starts.append(1)
        probe._proc = replacement  # type: ignore[assignment]
        probe.status = RecordingStatusFact(state="idle", received_mono=time.monotonic(), probe_available=True)

    probe._terminate_proc_sync = terminate  # type: ignore[method-assign]
    probe._spawn_probe = spawn  # type: ignore[method-assign]
    first = asyncio.create_task(probe._restart_probe(expected_proc=old_proc))
    await asyncio.to_thread(terminating.wait, 1)
    second = asyncio.create_task(probe._restart_probe(expected_proc=old_proc))
    await asyncio.sleep(0)
    release_termination.set()
    assert await first is True
    assert await second is False
    assert starts == [1]
    assert probe._proc is replacement


async def test_takeover_stop_fails_fast_when_probe_exits(tmp_path: Path) -> None:
    crashing_probe = textwrap.dedent("""
        import json, sys
        print(json.dumps({"type": "ready"}), flush=True)
        print(json.dumps({
            "type": "status",
            "state": "recording",
            "session_id": "sess-1",
            "request_id": "req-1",
        }), flush=True)
        for line in sys.stdin:
            if "takeover_stop" in line:
                sys.exit(1)
    """)
    svc, _ = probe_service(
        probe_config(tmp_path, takeover_stop_enabled=True, status_timeout_s=5.0),
        [crashing_probe],
        probe_check_interval_s=0.1,
        probe_restart_cooldown_s=5.0,
    )
    await svc.start()
    try:
        await eventually(lambda: svc.current_status().state == "recording")
        started = time.monotonic()
        ok, msg = await svc.takeover_stop("sess-1", "req-1")
        assert ok is False
        assert "探针已退出" in msg
        assert time.monotonic() - started < 3.0
    finally:
        await svc.stop()
