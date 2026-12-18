"""Read available storage from POSIX df output across filesystem sources."""

from __future__ import annotations

from dataclasses import replace
import subprocess

import pytest

from rp_app.config import load_config
from rp_app.robotlink.service import RobotLinkService


@pytest.mark.parametrize("source", ["/dev/mmcblk0p1", "tmpfs", "overlay", "server:/recordings"])
async def test_refresh_disk_accepts_non_device_filesystems(tmp_path, monkeypatch, source):
    cfg = load_config(mock_mode=False, data_dir=tmp_path)
    service = RobotLinkService(cfg, lambda _: None)
    output = (
        "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
        f"{source} 8388608 4194304 4194304 50% /recordings\n"
    )
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    monkeypatch.setattr("rp_app.robotlink.service.subprocess.run", run)
    result = await service.refresh_disk()
    assert result.board_gb == 4.0
    assert len(calls) == 1 and "df -Pk " in calls[0][-1]


@pytest.mark.parametrize("returncode, output", [
    (255, "ssh: connection failed"), (0, ""),
    (0, "Filesystem 1024-blocks Used Available Capacity Mounted on\n"),
    (0, "/dev/root 1000 500 unknown 50% /\n"),
])
async def test_refresh_disk_retains_last_value_when_unreadable(tmp_path, monkeypatch, returncode, output):
    service = RobotLinkService(load_config(mock_mode=False, data_dir=tmp_path), lambda _: None)
    service.last_disk = replace(service.last_disk, board_gb=2.5)
    monkeypatch.setattr("rp_app.robotlink.service.subprocess.run",
                        lambda argv, **_: subprocess.CompletedProcess(argv, returncode, stdout=output))
    result = await service.refresh_disk()
    assert result.board_gb == 2.5
