"""Tests for RobotLinkService probe recovery (NIC up/flap, stale board check) and stderr draining."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import textwrap
import threading
import time

from rp_app.config import load_config
from rp_app.robotlink import BoardServiceManager, CommandRunResult, RecordingStatusFact, RobotLinkService
from rp_app.robotlink.probe import (
    local_ip_bindable,
    nic_carrier_snapshot,
    read_dds_whitelist_ips,
)


def _fake_probe_script(body: str) -> str:
    return textwrap.dedent(body).strip()


def _make_popen_factory(scripts: list[str], spawned_pids: list[int]):
    """Replace subprocess.Popen so each probe spawn runs the next inline Python script."""
    real_popen = subprocess.Popen
    call_idx = 0

    def fake_popen(_argv, **kwargs):
        nonlocal call_idx
        idx = min(call_idx, len(scripts) - 1)
        call_idx += 1
        proc = real_popen(
            [sys.executable, "-u", "-c", scripts[idx]],
            stdin=kwargs.get("stdin"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            bufsize=kwargs.get("bufsize", 0),
        )
        spawned_pids.append(proc.pid)
        return proc

    return fake_popen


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
    (fake_net / "lo").mkdir(parents=True)
    (fake_net / "lo" / "carrier_changes").write_text("0\n", encoding="utf-8")
    (fake_net / "enp131s0").mkdir(parents=True)
    (fake_net / "enp131s0" / "carrier_changes").write_text("12\n", encoding="utf-8")
    assert nic_carrier_snapshot(fake_net) == (("enp131s0", "12"),)


async def test_probe_respawns_when_whitelist_ip_becomes_ready(tmp_path: Path) -> None:
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), ros_setup_local=str(ros_setup), status_timeout_s=2.0)

    # First probe starts before NIC is up: emits ready, never emits status, waits for stdin EOF/shutdown.
    probe_before_nic = _fake_probe_script("""
        import json, sys
        print(json.dumps({"type": "ready"}), flush=True)
        for line in sys.stdin:
            if "shutdown" in line:
                break
    """)
    # Second probe starts after NIC is up: emits ready and continuous idle status.
    probe_after_nic = _fake_probe_script("""
        import json, sys, threading
        stop = threading.Event()
        def reader():
            for line in sys.stdin:
                if "shutdown" in line:
                    stop.set()
                    break
            stop.set()
        threading.Thread(target=reader, daemon=True).start()
        print(json.dumps({"type": "ready"}), flush=True)
        while not stop.is_set():
            print(json.dumps({"type": "status", "state": "idle"}), flush=True)
            stop.wait(0.05)
    """)

    spawned: list[int] = []
    net_state = [False, (("enp131s0", "1"),)]
    statuses: list[RecordingStatusFact] = []
    svc = RobotLinkService(
        cfg,
        statuses.append,
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.1,
        probe_stale_respawn_s=5.0,
        net_state_fn=lambda: (bool(net_state[0]), net_state[1]),
        popen_factory=_make_popen_factory([probe_before_nic, probe_after_nic], spawned),
    )
    await svc.start()
    try:
        await asyncio.sleep(0.25)
        # While NIC is still down, probe must NOT thrash-respawn.
        assert len(spawned) == 1
        assert svc.current_status().state == "unknown"

        # Simulate robot cable plugged in -> 192.168.137.10 becomes bindable.
        net_state[0] = True
        net_state[1] = (("enp131s0", "2"),)

        for _ in range(40):
            if svc.current_status().state == "idle":
                break
            await asyncio.sleep(0.05)

        assert len(spawned) == 2
        assert svc.current_status().state == "idle"
        assert svc.status.probe_available is True

        # While status is fresh, carrier changes must NOT restart a healthy probe.
        net_state[1] = (("enp131s0", "3"),)
        await asyncio.sleep(0.25)
        assert len(spawned) == 2
    finally:
        await svc.stop()


async def test_probe_respawns_on_carrier_flap_and_board_check(tmp_path: Path) -> None:
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), ros_setup_local=str(ros_setup), status_timeout_s=2.0)

    silent_probe = _fake_probe_script("""
        import json, sys
        print(json.dumps({"type": "ready"}), flush=True)
        for line in sys.stdin:
            if "shutdown" in line:
                break
    """)
    healthy_probe = _fake_probe_script("""
        import json, sys, threading
        stop = threading.Event()
        def reader():
            for line in sys.stdin:
                if "shutdown" in line:
                    stop.set()
                    break
            stop.set()
        threading.Thread(target=reader, daemon=True).start()
        print(json.dumps({"type": "ready"}), flush=True)
        while not stop.is_set():
            print(json.dumps({"type": "status", "state": "idle"}), flush=True)
            stop.wait(0.05)
    """)

    spawned: list[int] = []

    async def fake_ssh(_argv, _timeout, _name) -> CommandRunResult:
        lines = "\n".join(f"\t100{i}.{name}\t(Detached)" for i, name in enumerate(cfg.robot.sessions))
        return CommandRunResult(0, f"__RP_APP_SCREEN__\nThere are screens on:\n{lines}\n")

    manager = BoardServiceManager(cfg.robot, command_runner=fake_ssh)
    net_state = [True, (("enp131s0", "10"),)]
    svc = RobotLinkService(
        cfg,
        lambda _s: None,
        board_service_manager=manager,
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.1,
        probe_stale_respawn_s=30.0,
        net_state_fn=lambda: (bool(net_state[0]), net_state[1]),
        popen_factory=_make_popen_factory([silent_probe, silent_probe, healthy_probe], spawned),
    )
    await svc.start()
    try:
        await asyncio.sleep(0.15)
        assert len(spawned) == 1

        # 1) Carrier flap while stale triggers respawn #2.
        net_state[1] = (("enp131s0", "12"),)
        for _ in range(40):
            if len(spawned) >= 2:
                break
            await asyncio.sleep(0.05)
        assert len(spawned) == 2

        # 2) Explicit board check finding 4 running sessions while status is still unknown triggers respawn #3 -> recovers.
        await asyncio.sleep(0.15)
        fact = await svc.check_board_services()
        assert fact.state == "running"
        assert len(spawned) == 3

        for _ in range(40):
            if svc.current_status().state == "idle":
                break
            await asyncio.sleep(0.05)
        assert svc.current_status().state == "idle"
    finally:
        await svc.stop()


async def test_probe_drains_large_stderr_without_deadlock(tmp_path: Path) -> None:
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), ros_setup_local=str(ros_setup), status_timeout_s=2.0)

    # Emit >128 KB to stderr (exceeds Linux 64 KB pipe buffer) before reporting idle on stdout.
    noisy_probe = _fake_probe_script("""
        import json, sys, threading
        stop = threading.Event()
        def reader():
            for line in sys.stdin:
                if "shutdown" in line:
                    stop.set()
                    break
            stop.set()
        threading.Thread(target=reader, daemon=True).start()
        print(json.dumps({"type": "ready"}), flush=True)
        for _ in range(4000):
            sys.stderr.write("sequence size exceeds remaining buffer\\n")
        sys.stderr.flush()
        while not stop.is_set():
            print(json.dumps({"type": "status", "state": "idle"}), flush=True)
            stop.wait(0.05)
    """)

    spawned: list[int] = []
    svc = RobotLinkService(
        cfg,
        lambda _s: None,
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.5,
        net_state_fn=lambda: (True, ()),
        popen_factory=_make_popen_factory([noisy_probe], spawned),
    )
    await svc.start()
    try:
        for _ in range(60):
            if svc.current_status().state == "idle":
                break
            await asyncio.sleep(0.05)
        assert svc.current_status().state == "idle"
        assert len(spawned) == 1
    finally:
        await svc.stop()


async def test_probe_permanent_unavailable_does_not_respawn_loop(tmp_path: Path) -> None:
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    cfg = replace(load_config(mock_mode=False, data_dir=tmp_path), ros_setup_local=str(ros_setup))

    unavailable_probe = _fake_probe_script("""
        import json
        print(json.dumps({"type": "unavailable", "reason": "missing capture_recorder"}), flush=True)
    """)

    spawned: list[int] = []
    svc = RobotLinkService(
        cfg,
        lambda _s: None,
        probe_check_interval_s=0.05,
        probe_restart_cooldown_s=0.05,
        net_state_fn=lambda: (True, ()),
        popen_factory=_make_popen_factory([unavailable_probe], spawned),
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
    ros_setup = tmp_path / "setup.bash"
    ros_setup.write_text("# dummy\n", encoding="utf-8")
    cfg = replace(
        load_config(mock_mode=False, data_dir=tmp_path),
        ros_setup_local=str(ros_setup),
        takeover_stop_enabled=True,
        status_timeout_s=5.0,
    )

    crashing_probe = _fake_probe_script("""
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

    spawned: list[int] = []
    svc = RobotLinkService(
        cfg,
        lambda _s: None,
        probe_check_interval_s=0.1,
        probe_restart_cooldown_s=5.0,
        net_state_fn=lambda: (True, ()),
        popen_factory=_make_popen_factory([crashing_probe], spawned),
    )
    await svc.start()
    try:
        for _ in range(40):
            if svc.current_status().state == "recording":
                break
            await asyncio.sleep(0.05)
        assert svc.current_status().state == "recording"

        started = time.monotonic()
        ok, msg = await svc.takeover_stop("sess-1", "req-1")
        elapsed = time.monotonic() - started
        assert ok is False
        assert "探针已退出" in msg
        assert elapsed < 3.0
    finally:
        await svc.stop()
