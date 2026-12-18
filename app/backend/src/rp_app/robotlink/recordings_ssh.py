"""B4 data-side channel (backend/docs/data.md §3.1): robot recording listing, deletion and pulls.

Everything goes through rp_teleop's `transfer.Remote` and its stdlib helper sent over SSH; we only
add a TTL cache with single flight, offline fallback to the last listing, and a mock robot that runs
the very same helper code against a local directory.

Reads never wait for an expired cache: `current()` returns the last listing at once and refreshes it in the
background (stale-while-revalidate). A robot that accepts TCP but never answers SSH costs a full connect
timeout per attempt, and page loads must not pay it. Only the first listing and an explicit `invalidate()`
(after a transfer, cleanup or recording change) make readers wait for fresh data.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import shutil
import subprocess
import threading
import time
from types import ModuleType
from typing import Any, Callable, Protocol

from ..config import AppConfig
from ..library.tools import load_transfer
from ..library.metadata import isolate_remote_row

logger = logging.getLogger(__name__)
LIST_TIMEOUT_S = 30.0


class RobotChannel(Protocol):
    """What the data module needs from the robot: rp_teleop's `Remote` interface."""

    host: str
    root: str

    def query(self, operation: str, name: str | None = None) -> Any: ...

    def copy(self, name: str, destination: Path) -> None: ...


def transfer_config(config: AppConfig) -> dict[str, Any]:
    r = config.robot
    return {
        "host": f"{r.user}@{r.host}",
        "port": r.port,
        "remote_root": r.remote_root,
        "connect_timeout": config.ssh_connect_timeout_s,
        "local_root": str(config.local_recordings_dir),
    }


def ssh_channel(config: AppConfig, transfer: ModuleType) -> RobotChannel:
    remote = transfer.Remote(transfer_config(config), batch_mode=True)
    # BatchMode alone fails on unknown keys; make the policy explicit (data.md §3.1).
    remote.ssh += ["-o", "StrictHostKeyChecking=yes"]
    return remote


class MockRobotChannel:
    """A robot whose recording root is a local directory; runs transfer.py's own remote helper."""

    def __init__(self, transfer: ModuleType, root: Path, *, host: str, bytes_per_s: float = 40e6) -> None:
        self._transfer = transfer
        self.host = host
        self.root = str(root)
        self.online = True
        self.bytes_per_s = bytes_per_s
        self.cancel_event: threading.Event | None = None
        self.on_progress: Callable[[float], None] | None = None
        self.on_copied: Callable[[], None] | None = None

    def _check(self) -> None:
        if not self.online:
            raise subprocess.CalledProcessError(255, ["ssh", self.host], "ssh: connect to host: No route to host")

    def query(self, operation: str, name: str | None = None) -> Any:
        self._check()
        Path(self.root).mkdir(parents=True, exist_ok=True)
        return json.loads(json.dumps(self._transfer.remote_operation(operation, self.root, name)))

    def copy(self, name: str, destination: Path) -> None:
        """Chunked copy standing in for rsync --partial: resumable, cancellable, reports progress."""
        self._check()
        source = Path(self.root) / self._transfer.session_name(name)
        files = self._transfer.files_in(source)
        total = sum(p.stat().st_size for p in files) or 1
        done = 0
        for path in files:
            target = Path(destination) / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            size = path.stat().st_size
            have = target.stat().st_size if target.is_file() else 0
            if have > size:
                target.unlink()
                have = 0
            with path.open("rb") as src, target.open("ab") as dst:
                src.seek(have)
                done += have
                while True:
                    if self.cancel_event is not None and self.cancel_event.is_set():
                        raise KeyboardInterrupt
                    self._check()
                    block = src.read(256 * 1024)
                    if not block:
                        break
                    dst.write(block)
                    done += len(block)
                    if self.on_progress:
                        self.on_progress(done / total)
                    time.sleep(len(block) / self.bytes_per_s)
            shutil.copystat(path, target)
        if self.on_copied:
            self.on_copied()


@dataclass
class RemoteListing:
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    online: bool = False
    error: str | None = None
    fetched: bool = False
    fetched_at: float = 0.0


class RemoteRecordings:
    """Robot recording list with a TTL cache, single flight and offline fallback."""

    def __init__(self, channel_factory: Callable[[], RobotChannel], *, ttl_s: float, on_refreshed: Callable[[], None] | None = None) -> None:
        self._factory = channel_factory
        self._ttl = ttl_s
        self._listing = RemoteListing()
        self._lock = asyncio.Lock()
        self._stale = True
        self._background: asyncio.Task[RemoteListing] | None = None
        self.on_refreshed = on_refreshed

    @property
    def last(self) -> RemoteListing:
        return self._listing

    def invalidate(self) -> None:
        self._stale = True

    def _fresh(self) -> bool:
        return not self._stale and time.monotonic() - self._listing.fetched_at < self._ttl

    async def current(self) -> RemoteListing:
        """The listing for a read: never waits for an expired cache, only for a first or invalidated one."""
        if self._fresh():
            return self._listing
        if self._stale or not self._listing.fetched_at:
            return await self.get()
        if self._background is None or self._background.done():
            self._background = asyncio.create_task(self._refresh_in_background(), name="rp-data-remote-refresh")
        return self._listing

    async def _refresh_in_background(self) -> RemoteListing:
        listing = await self.get()
        if self.on_refreshed is not None:
            self.on_refreshed()
        return listing

    async def get(self, *, force: bool = False) -> RemoteListing:
        if not force and self._fresh():
            return self._listing
        async with self._lock:
            # Another caller may have refreshed while we waited.
            if not force and self._fresh():
                return self._listing
            self._stale = False
            try:
                rows = await asyncio.wait_for(asyncio.to_thread(self._list), timeout=LIST_TIMEOUT_S)
                self._listing = RemoteListing(
                    rows={r["name"]: isolate_remote_row(r) for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)},
                    online=True, error=None, fetched=True, fetched_at=time.monotonic(),
                )
            except Exception as exc:  # SSH timeout, refusal, auth failure, bad JSON.
                message = _describe(exc)
                if self._listing.online or self._listing.error != message:
                    logger.warning("读取板端录制清单失败: %s", message)
                self._listing = RemoteListing(
                    rows=self._listing.rows, online=False, error=message,
                    fetched=self._listing.fetched, fetched_at=time.monotonic(),
                )
            return self._listing

    def _list(self) -> list[dict[str, Any]]:
        rows = self._factory().query("list")
        if not isinstance(rows, list):
            raise ValueError("板端清单格式无效")
        return rows


def _describe(exc: BaseException) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return "读取板端清单超时"
    if isinstance(exc, subprocess.CalledProcessError):
        return f"SSH 连接失败 (退出码 {exc.returncode})"
    if isinstance(exc, FileNotFoundError):
        return "本机缺少 ssh"
    return str(exc) or exc.__class__.__name__


def make_channel_factory(
    config: AppConfig, mock_root: Path | None = None, *, fast: bool = False,
) -> tuple[Callable[[], RobotChannel], MockRobotChannel | None]:
    transfer = load_transfer(config.teleop_dir)
    if mock_root is not None:
        mock = MockRobotChannel(transfer, mock_root, host=transfer_config(config)["host"], bytes_per_s=4e9 if fast else 12e6)
        return (lambda: mock), mock
    return (lambda: ssh_channel(config, transfer)), None
