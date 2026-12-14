"""Robot-link doubles: recording facts, scripted board shell, and an offline real RobotLinkService."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import time
from typing import Any

from rp_app.gateway import AppRuntime
from rp_app.robotlink import (
    BoardServiceManager,
    CommandRunResult,
    DiskUsage,
    RecordingStatusFact,
    RobotLinkService,
    RobotTriggerClient,
)


def screen_out(sessions: list[str] | tuple[str, ...]) -> str:
    """Render ``screen -ls`` output as the board-service check expects it."""
    if not sessions:
        return "__RP_APP_SCREEN__\nNo Sockets found in /run/screen/S-robo.\n"
    lines = ["__RP_APP_SCREEN__", "There are screens on:"]
    lines += [f"\t{pid}.{name}\t(Detached)" for pid, name in enumerate(sessions, start=1001)]
    return "\n".join(lines) + "\n"


def recording(**fields: Any) -> RecordingStatusFact:
    """A fresh, probe-backed recording fact (board reports an active recording by default)."""
    defaults: dict[str, Any] = {
        "state": "recording",
        "probe_available": True,
        "received_mono": time.monotonic(),
    }
    return RecordingStatusFact(**{**defaults, **fields})


def foreign_recording(session_id: str = "foreign-session", request_id: str = "foreign-request") -> RecordingStatusFact:
    """A recording this app did not start — the workflow must treat it as an orphan."""
    return recording(session_id=session_id, request_id=request_id)


def publish_status(runtime: AppRuntime, fact: RecordingStatusFact) -> None:
    """Make ``fact`` the robot's current status and deliver it to the workflow."""
    runtime.robot.status = fact
    runtime.workflow.on_robot_status(fact)


class BoardShell:
    """Scripted SSH command runner for ``BoardServiceManager`` backed by a mutable session list.

    ``board-stop`` clears all sessions, ``board-start`` brings up every configured session, and any
    other call (``board-check``) reports the current sessions. ``gates`` lets a test pause a call by
    log name until it releases the gate.
    """

    def __init__(self, sessions: list[str] | tuple[str, ...], *, all_sessions: tuple[str, ...] = ()) -> None:
        self.sessions = list(sessions)
        self.all_sessions = tuple(all_sessions) or tuple(sessions)
        self.calls: list[str] = []
        self.gates: dict[str, Gate] = {}

    def gate(self, name: str) -> Gate:
        self.gates[name] = Gate()
        return self.gates[name]

    def count(self, name: str) -> int:
        return self.calls.count(name)

    async def __call__(self, _argv: list[str], _timeout_s: float, name: str) -> CommandRunResult:
        self.calls.append(name)
        gate = self.gates.get(name)
        if gate is not None:
            await gate.pass_through()
        if name == "board-stop":
            self.sessions.clear()
            return CommandRunResult(0, "stopped")
        if name == "board-start":
            self.sessions = list(self.all_sessions)
            return CommandRunResult(0, "started")
        return CommandRunResult(0, screen_out(self.sessions))


class Gate:
    """A one-shot rendezvous: the caller signals ``entered`` and blocks until ``release()``."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._released = asyncio.Event()

    async def pass_through(self) -> None:
        self.entered.set()
        await self._released.wait()

    def release(self) -> None:
        self._released.set()


class OfflineRobotLinkService(RobotLinkService):
    """Real RobotLinkService that never touches the network: no SSH ``df``, no Trigger controls."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("trigger_client", RobotTriggerClient(args[0].robot, runner=_refuse_robot_control))
        super().__init__(*args, **kwargs)

    async def refresh_disk(self) -> DiskUsage:
        self.last_disk = replace(self.last_disk, checked_mono=time.monotonic())
        return self.last_disk


def _refuse_robot_control(argv: list[str], _timeout_s: float) -> tuple[int, str]:
    raise AssertionError(f"unexpected robot control in test: {argv[-1]}")


def install_board_shell(runtime: AppRuntime, shell: BoardShell) -> OfflineRobotLinkService:
    """Swap the runtime's robot link for an offline real service driven by ``shell``."""
    manager = BoardServiceManager(runtime.config.robot, command_runner=shell)
    robot = OfflineRobotLinkService(runtime.config, runtime._on_robot_status, board_service_manager=manager)
    runtime.robot = runtime.workflow.robot = robot
    return robot
