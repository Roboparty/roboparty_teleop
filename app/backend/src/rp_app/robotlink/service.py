"""B4 RobotLinkService facade coordinating ROS probe, SSH disk/session queries, and Trigger controls."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import shlex
import shutil
import subprocess
import time
from typing import Callable

from ..config import AppConfig
from .board_services import BoardServiceManager, BoardServiceOutcome, BoardSessionFact
from .control import RobotControlOutcome, RobotTriggerClient
from .probe import RecordingStatusFact, RosProbeSupervisor
from .ssh import build_ssh_argv, validate_remote_path


@dataclass
class DiskUsage:
    board_gb: float | None
    local_gb: float
    checked_mono: float


class BaseRobotLinkService:
    """Common interface for real and mock B4 implementations."""

    def __init__(self, config: AppConfig, on_status: Callable[[RecordingStatusFact], None]) -> None:
        self.config = config
        self.on_status = on_status
        self._status = RecordingStatusFact()
        self.takeover_supported = False
        self.last_disk = DiskUsage(board_gb=None, local_gb=self._local_free_gb(), checked_mono=0.0)
        self.board_sessions = BoardSessionFact(sessions={s: False for s in config.robot.sessions})

    @property
    def status(self) -> RecordingStatusFact:
        return self._status

    @status.setter
    def status(self, value: RecordingStatusFact) -> None:
        self._status = value

    def _local_free_gb(self) -> float:
        target = self.config.local_recordings_dir
        probe = target if target.exists() else self.config.repo_root
        try:
            usage = shutil.disk_usage(probe)
            return round(usage.free / (1024**3), 1)
        except OSError:
            return 0.0

    def current_status(self) -> RecordingStatusFact:
        s = self.status
        if s.received_mono is None or (time.monotonic() - s.received_mono) > self.config.status_timeout_s:
            return replace(s, state="unknown", missing_topics=list(s.missing_topics))
        return s

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    async def refresh_disk(self) -> DiskUsage:
        raise NotImplementedError

    async def execute_control(self, action_id: str) -> RobotControlOutcome:
        raise NotImplementedError

    async def check_board_services(self) -> BoardSessionFact:
        raise NotImplementedError

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        raise NotImplementedError

    async def stop_board_services(self, *, before_stop: Callable[[BoardSessionFact], None]) -> BoardServiceOutcome:
        raise NotImplementedError

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        raise NotImplementedError


class RobotLinkService(BaseRobotLinkService):
    """Real B4 implementation: ROS 2 Humble probe supervisor + SSH df/screen + whitelisted controls."""

    def __init__(
        self,
        config: AppConfig,
        on_status: Callable[[RecordingStatusFact], None],
        *,
        trigger_client: RobotTriggerClient | None = None,
        board_service_manager: BoardServiceManager | None = None,
        probe_supervisor: RosProbeSupervisor | None = None,
        probe_check_interval_s: float = 0.5,
        probe_restart_cooldown_s: float = 2.0,
        probe_stale_respawn_s: float = 8.0,
        net_state_fn: Callable[[], tuple[bool, tuple[tuple[str, str], ...]]] | None = None,
        popen_factory: Callable[..., subprocess.Popen[bytes]] | None = None,
    ) -> None:
        super().__init__(config, on_status)
        self.trigger_client = trigger_client or RobotTriggerClient(config.robot)
        self.board_service_manager = board_service_manager or BoardServiceManager(
            config.robot,
            log_dir=config.data_dir / "logs",
        )
        self.probe = probe_supervisor or RosProbeSupervisor(
            config,
            on_status,
            is_board_active=lambda: self.board_sessions.state in ("running", "partial"),
            check_interval_s=probe_check_interval_s,
            restart_cooldown_s=probe_restart_cooldown_s,
            stale_respawn_s=probe_stale_respawn_s,
            net_state_fn=net_state_fn,
            popen_factory=popen_factory,
        )
        self.takeover_supported = config.takeover_stop_enabled

    @property
    def status(self) -> RecordingStatusFact:
        return self.probe.status

    @status.setter
    def status(self, value: RecordingStatusFact) -> None:
        self.probe.status = value

    def current_status(self) -> RecordingStatusFact:
        return self.probe.current_status()

    async def start(self) -> None:
        await self.probe.start()

    async def stop(self) -> None:
        await self.probe.stop()

    async def refresh_disk(self) -> DiskUsage:
        local_gb = self._local_free_gb()
        board_gb: float | None = self.last_disk.board_gb
        try:
            root = validate_remote_path(self.config.robot.remote_root)
            argv = build_ssh_argv(self.config.robot, f"df -Pk {shlex.quote(root)}", connect_timeout_s=5)

            def _run_df() -> float | None:
                res = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=8, check=False)
                if res.returncode != 0:
                    return None
                for line in res.stdout.splitlines():
                    fields = line.split()
                    if len(fields) < 6:
                        continue
                    try:
                        available_kib = int(fields[3])
                    except ValueError:
                        continue
                    return round(available_kib / (1024 * 1024), 1)
                return None

            val = await asyncio.to_thread(_run_df)
            if val is not None:
                board_gb = val
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

        self.last_disk = DiskUsage(board_gb=board_gb, local_gb=local_gb, checked_mono=time.monotonic())
        return self.last_disk

    async def execute_control(self, action_id: str) -> RobotControlOutcome:
        return await self.trigger_client.execute(action_id)

    async def check_board_services(self) -> BoardSessionFact:
        fact = await self.board_service_manager.check_sessions()
        self.board_sessions = fact
        if fact.state in ("running", "partial"):
            await self.probe.recover_after_board_active()
        return fact

    async def start_board_services(self, *, ego: bool = True, password: str | None = None) -> BoardServiceOutcome:
        outcome, fact = await self.board_service_manager.start_services(ego=ego, password=password)
        self.board_sessions = fact
        if fact.state in ("running", "partial"):
            await self.probe.recover_after_board_active()
        return outcome

    async def stop_board_services(self, *, before_stop: Callable[[BoardSessionFact], None]) -> BoardServiceOutcome:
        def validate(fresh: BoardSessionFact) -> None:
            self.board_sessions = fresh
            before_stop(fresh)

        outcome, fact = await self.board_service_manager.stop_services(before_stop=validate)
        self.board_sessions = fact
        return outcome

    async def takeover_stop(self, session_id: str, request_id: str) -> tuple[bool, str]:
        if not self.takeover_supported:
            return False, "当前板端未启用网页接管停止, 请在板端处理"
        return await self.probe.takeover_stop(session_id, request_id)
