"""B8 Rerun web viewer hosting (backend/docs/data.md §6.3).

One viewer process per recording, reused across opens, at most `limit` alive (LRU), reaped after
`idle_timeout_s` without heartbeat. While alive it holds the `viewer:<session_id>` read lock that
blocks cache/local cleanup. In mock mode no process is started: the viewer is a sketch on the page.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import os
import signal
import socket
import time
from typing import Any
import uuid

from ..config import AppConfig
from ..library.tools import REPLAY_VENV_REL
from ..jobs.runners import _child_setup

logger = logging.getLogger(__name__)


class ViewerStartupError(RuntimeError):
    """The isolated web server failed to become ready."""


@dataclass
class Viewer:
    viewer_id: str
    session_id: str
    port: int | None
    proc: asyncio.subprocess.Process | None
    last_seen: float = field(default_factory=time.monotonic)

    @property
    def exited(self) -> bool:
        return self.proc is not None and self.proc.returncode is not None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class ViewerManager:
    def __init__(self, config: AppConfig, *, mock: bool, on_change=lambda: None) -> None:
        self.config = config
        self.mock = mock
        self.limit = max(1, config.replay_viewer_limit)
        self.idle_timeout_s = config.replay_viewer_idle_timeout_s
        self.on_change = on_change
        self._viewers: dict[str, Viewer] = {}
        self._reaper: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def sessions(self) -> frozenset[str]:
        return frozenset(s for s, v in self._viewers.items() if not v.exited)

    def get(self, session_id: str) -> Viewer | None:
        return self._viewers.get(session_id)

    def by_id(self, viewer_id: str) -> Viewer | None:
        return next((v for v in self._viewers.values() if v.viewer_id == viewer_id), None)

    def start(self) -> None:
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.create_task(self._reap_loop(), name="rp-replay-viewer-reaper")

    async def stop(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
            try:
                await self._reaper
            except asyncio.CancelledError:
                pass
            self._reaper = None
        for sid in list(self._viewers):
            await self.close(sid)

    async def open(self, session_id: str, rrd_url_for) -> Viewer:
        """Reuse or start the viewer for this recording. `rrd_url_for(viewer_id)` builds the same-origin URL."""
        async with self._lock:
            existing = self._viewers.get(session_id)
            if existing is not None and not existing.exited:
                existing.last_seen = time.monotonic()
                return existing
            if existing is not None:
                await self._terminate(existing)
                self._viewers.pop(session_id, None)
            while len(self._viewers) >= self.limit:
                oldest = min(self._viewers.values(), key=lambda v: v.last_seen)
                await self._terminate(oldest)
                self._viewers.pop(oldest.session_id, None)
            viewer_id = f"v{uuid.uuid4().hex[:10]}"
            proc, port = None, None
            if not self.mock:
                port = _free_port()
                python = self.config.teleop_dir / REPLAY_VENV_REL / "bin" / "python"
                # The SDK console script forks a native child. Exec it in-place so the native
                # server retains PDEATHSIG and dies even if the backend receives SIGKILL.
                launch = (
                    f"import os, sys, rerun_cli; os.getppid() == {os.getpid()} or os._exit(1); "
                    "from pathlib import Path; "
                    "binary = os.environ.get('RERUN_CLI_PATH') or str(Path(rerun_cli.__file__).with_name('rerun')); "
                    "os.execv(binary, [binary, *sys.argv[1:]])"
                )
                proc = await asyncio.create_subprocess_exec(
                    str(python), "-I", "-c", launch, "--serve-web", "--bind", "127.0.0.1", "--web-viewer-port", str(port), rrd_url_for(viewer_id),
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    preexec_fn=_child_setup,
                )
            viewer = Viewer(viewer_id=viewer_id, session_id=session_id, port=port, proc=proc)
            try:
                if port is not None:
                    await self._wait_ready(viewer)
            except BaseException:
                await self._terminate(viewer)
                raise
            self._viewers[session_id] = viewer
        self.on_change()
        return viewer

    async def _wait_ready(self, viewer: Viewer) -> None:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if viewer.exited:
                raise ViewerStartupError("回放查看器启动后退出，请检查 .venv-replay 环境")
            try:
                _reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", viewer.port), timeout=0.5)
                writer.close()
                await writer.wait_closed()
                return
            except (OSError, asyncio.TimeoutError):
                await asyncio.sleep(0.05)
        raise ViewerStartupError("回放查看器启动超时，请稍后重试")

    def heartbeat(self, session_id: str) -> bool:
        viewer = self._viewers.get(session_id)
        if viewer is None or viewer.exited:
            return False
        viewer.last_seen = time.monotonic()
        return True

    async def close(self, session_id: str) -> None:
        async with self._lock:
            viewer = self._viewers.pop(session_id, None)
            if viewer is not None:
                await self._terminate(viewer)
                self.on_change()

    async def _terminate(self, viewer: Viewer) -> None:
        proc = viewer.proc
        if proc is None or proc.returncode is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except ProcessLookupError:
            await proc.wait()
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()

    async def _reap_loop(self) -> None:
        while True:
            await asyncio.sleep(30.0)
            await self.reap_idle()

    async def reap_idle(self) -> None:
        async with self._lock:
            now = time.monotonic()
            for sid, viewer in list(self._viewers.items()):
                if now - viewer.last_seen > self.idle_timeout_s or viewer.exited:
                    logger.info("回收空闲回放查看器 %s", sid)
                    self._viewers.pop(sid)
                    await self._terminate(viewer)
                    self.on_change()

    def describe(self) -> dict[str, Any]:
        return {s: {"viewer_id": v.viewer_id, "exited": v.exited} for s, v in self._viewers.items()}
