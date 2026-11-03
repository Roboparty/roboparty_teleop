"""Exercise transfer integrity and retries without requiring a robot or ROS."""

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


MODULE = Path(__file__).parents[1] / "src/rp_teleop/recording/transfer.py"
spec = importlib.util.spec_from_file_location("recording_transfer", MODULE)
transfer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transfer)


def recording(root, name="session_1", status="saved", start=1_000_000_000):
    directory = root / name
    (directory / "bag").mkdir(parents=True)
    (directory / "session.json").write_text(json.dumps({
        "status": status, "start_time_ns": start, "closed_time_ns": start + 2_000_000_000,
    }))
    (directory / "bag/metadata.yaml").write_text("rosbag2_bagfile_information: {}\n")
    (directory / "bag/bag_0.mcap").write_bytes(b"synthetic recording payload" * 100)
    return directory


class LocalRemote:
    host = "test-robot"

    def __init__(self, root):
        self.root = str(root)
        self.copies = 0

    def query(self, operation, name=None):
        return transfer.remote_operation(operation, self.root, name)

    def copy(self, name, destination):
        self.copies += 1
        subprocess.run(["rsync", "-rt", "--checksum", "--partial", "--partial-dir=.rsync-partial",
                        str(Path(self.root) / name) + "/", str(destination) + "/"], check=True)


def test_pull_reuse_and_corrupt_existing_copy(tmp_path):
    source = recording(tmp_path / "robot")
    remote = LocalRemote(source.parent)
    local = tmp_path / "local"
    with transfer.transfer_lock(local):
        target = transfer.pull_one(remote, local, source.name)
        assert transfer.snapshot(target) == transfer.snapshot(source)
        assert not (local / ".incoming" / source.name).exists()
        transfer.pull_one(remote, local, source.name)
    assert remote.copies == 1
    report = json.loads((local / "transfers/session_1.json").read_text())
    assert report["status"] == "complete"
    original = (source / "bag/bag_0.mcap").read_bytes()
    (target / "bag/bag_0.mcap").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="without overwrite"):
        transfer.pull_one(remote, local, source.name)
    assert (target / "bag/bag_0.mcap").read_bytes() == b"corrupted"
    assert (source / "bag/bag_0.mcap").read_bytes() == original


def test_interrupted_download_retries_from_staging(tmp_path):
    source = recording(tmp_path / "robot")
    remote = LocalRemote(source.parent)
    local = tmp_path / "local"
    copy = remote.copy

    def interrupt(name, destination):
        (destination / "bag").mkdir()
        (destination / "bag/bag_0.mcap").write_bytes(b"partial")
        raise KeyboardInterrupt()

    remote.copy = interrupt
    with pytest.raises(KeyboardInterrupt):
        transfer.pull_one(remote, local, source.name)
    assert not (local / "raw/session_1").exists()
    assert json.loads((local / "transfers/session_1.json").read_text())["status"] == "interrupted"
    remote.copy = copy
    target = transfer.pull_one(remote, local, source.name)
    assert transfer.snapshot(target) == transfer.snapshot(source)


@pytest.mark.parametrize("change_source", [False, True])
def test_hash_mismatch_or_source_change_never_promotes(tmp_path, change_source):
    source = recording(tmp_path / "robot")
    remote = LocalRemote(source.parent)
    copy = remote.copy

    def corrupt(name, destination):
        copy(name, destination)
        path = source if change_source else destination
        (path / "bag/bag_0.mcap").write_bytes(b"changed")

    remote.copy = corrupt
    local = tmp_path / "local"
    with pytest.raises(ValueError, match="Source changed|SHA256 differs"):
        transfer.pull_one(remote, local, source.name)
    assert not (local / "raw/session_1").exists()
    assert (local / ".incoming/session_1").is_dir()
    assert json.loads((local / "transfers/session_1.json").read_text())["status"] == "failed"


def test_list_and_latest_ignore_active_and_unreadable_sessions(tmp_path):
    recording(tmp_path, "older", start=1_000_000_000)
    recording(tmp_path, "newer", start=3_000_000_000)
    recording(tmp_path, "active", status="recording", start=5_000_000_000)
    broken = recording(tmp_path, "broken")
    (broken / "session.json").write_text("{")
    rows = transfer.remote_operation("list", str(tmp_path))
    assert len(rows) == 4
    args = argparse.Namespace(session=None, latest=True)
    assert transfer.select_sessions(rows, args) == ["newer"]
    args.latest = False
    assert transfer.select_sessions(rows, args) == ["older", "newer"]
    args.session = "active"
    with pytest.raises(ValueError, match="not saved"):
        transfer.select_sessions(rows, args)


def test_reject_links_unsafe_session_names_and_concurrent_transfers(tmp_path):
    source = recording(tmp_path / "robot")
    (source / "link").symlink_to(source / "session.json")
    with pytest.raises(ValueError, match="symlink"):
        transfer.snapshot(source)
    for name in ("../session", "-option", "x/y", "x\n", "$(command)"):
        with pytest.raises(ValueError):
            transfer.session_name(name)
    local = tmp_path / "local"
    with transfer.transfer_lock(local):
        with pytest.raises(ValueError, match="Another transfer"):
            with transfer.transfer_lock(local):
                pass


def test_remote_helper_runs_standalone_with_spaces_in_root(tmp_path):
    source = recording(tmp_path / "robot with spaces")
    result = subprocess.run([sys.executable, "-I", "-", "--remote", "snapshot", str(source.parent), source.name],
                            input=MODULE.read_text(), capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == transfer.snapshot(source)


def test_cli_batch_continues_after_failure_and_replay_uses_verified_path(tmp_path, monkeypatch):
    source = recording(tmp_path / "robot")
    recording(source.parent, "session_2", start=4_000_000_000)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"host": "test-robot", "port": 22, "connect_timeout": 10,
                                  "remote_root": str(source.parent), "local_root": "unused"}))
    local = tmp_path / "local"
    remote = LocalRemote(source.parent)
    monkeypatch.setattr(transfer, "Remote", lambda *args: remote)
    copy = remote.copy

    def fail_first(name, destination):
        if name == "session_1":
            raise subprocess.CalledProcessError(23, "rsync")
        copy(name, destination)

    remote.copy = fail_first
    base = ["--config", str(config), "--local-root", str(local)]
    assert transfer.main([*base, "--all"]) == 1
    assert (local / "raw/session_2").is_dir()
    assert not (local / "raw/session_1").exists()
    commands = []
    monkeypatch.setattr(transfer.subprocess, "call", lambda cmd: commands.append(cmd) or 0)
    assert transfer.main([*base, "--latest", "--replay"]) == 0
    assert commands[0][1:] == [str(local / "raw/session_2"), "--output",
                               str(local / "replay/session_2"), "--mode", "local"]
