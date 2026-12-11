"""Hardware-free mock adapters for B3 teleop, standby preview, and PICO PC Service."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable
import uuid

from ..store.overlays import OverlayResult
from .parser import CHANNELS, WORKERS, TeleopFacts
from .pico_service import (
    DEFAULT_BINARY_NAME,
    BasePicoPcServiceManager,
    PicoServiceFact,
    PicoServiceState,
    _utc_iso,
)
from .preview import BaseStandbyPreviewService
from .service import BaseTeleopService, TeleopCommandResult
from .telemetry import CHANNEL_LABELS


class MockStandbyPreviewService(BaseStandbyPreviewService):
    """No-op standby preview adapter for --mock mode and automated tests."""


class MockTeleopService(BaseTeleopService):
    """Hardware-free B3 adapter for --mock mode and automated tests (no business logic here)."""

    def __init__(self, on_event: Callable[[str, dict[str, Any]], None], *, fast: bool = False) -> None:
        super().__init__(on_event)
        self.fast = fast
        self._seq = 0
        self._calib_task: asyncio.Task[None] | None = None
        self._fault_channel: str | None = None

    def _delay(self, seconds: float) -> float:
        return min(seconds, 0.03) if self.fast else seconds

    def telemetry_channels(self) -> list[dict[str, Any]]:
        connected = self.status == "running"
        out: list[dict[str, Any]] = []
        for ch in CHANNELS:
            if not connected:
                out.append({"ch": ch, "name": CHANNEL_LABELS[ch], "state": "na", "hz": None, "age_ms": None})
            elif self._fault_channel == ch:
                out.append({"ch": ch, "name": CHANNEL_LABELS[ch], "state": "stale", "hz": 0.0, "age_ms": 620})
            else:
                out.append({"ch": ch, "name": CHANNEL_LABELS[ch], "state": "live", "hz": 50.0, "age_ms": 11})
        return out

    async def start(
        self,
        *,
        device: str,
        task: str,
        publish: bool,
        dds_profile: Path | None = None,
    ) -> OverlayResult | None:
        self._cancel_calib()
        self.device = device
        self.task_name = task
        self.run_id = f"mock_run_{uuid.uuid4().hex[:8]}"
        self.config_hash = f"mock_{device}_{task}"
        self.transition_ms = 60 if self.fast else 2000
        self.preview_port = 8083 if device == "pnlink" else 8082
        self._fault_channel = None
        self.facts = TeleopFacts(
            mode="stand",
            publish=publish,
            aux_dj06="connected" if device == "pnlink" else "none",
            aux_xbox="none",
        )
        self.status = "starting"
        self.on_event("teleop_status", {"status": "starting", "device": device, "run_id": self.run_id})
        await asyncio.sleep(self._delay(0.45))
        for worker in WORKERS:
            self.facts.workers[worker] = True
        for ch in CHANNELS:
            self.facts.lanes[ch] = {"health": "live", "reason": "live", "arm": "requires-A"}
            self.facts.lane_seen_live[ch] = True
        self.facts.hardware_controls_unlocked = False
        self.facts.pn_capture_stream = device == "pnlink"
        self.status = "running"
        self.on_event("teleop_status", {"status": "running", "device": device, "run_id": self.run_id})
        return None

    async def stop(self, *, recording_active: bool = False, force: bool = False) -> None:
        if recording_active and not force:
            raise RuntimeError("RECORDING_ACTIVE")
        self._cancel_calib()
        self.status = "stopped"
        self.facts.mode = "stand"
        self.facts.hardware_controls_unlocked = False
        for ch in CHANNELS:
            self.facts.lanes[ch] = {"health": "unknown", "reason": "", "arm": "unknown"}
            self.facts.lane_seen_live[ch] = False
        self.on_event("teleop_status", {"status": "stopped"})

    def _emit_control(
        self,
        *,
        source: str,
        seq: int,
        action: str,
        mode_before: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> TeleopCommandResult:
        payload: dict[str, Any] = {
            "source": source,
            "seq": seq,
            "action": action,
            "ok": True,
            "mode": self.facts.mode,
            "publish": self.facts.publish,
        }
        if mode_before is not None:
            payload["mode_before"] = mode_before
        if extra:
            payload.update(extra)
        self.on_event("teleop_control", payload)
        return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        if self.status != "running":
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程未运行")
        self._seq += 1
        seq = self._seq
        source = str(kwargs.get("source") or "keyboard")

        if cmd in ("hw_lock", "hw_unlock"):
            self.facts.hardware_controls_unlocked = cmd == "hw_unlock"
            action = "HW_UNLOCK" if self.facts.hardware_controls_unlocked else "HW_LOCK"
            return self._emit_control(source=source, seq=seq, action=action, mode_before=self.facts.mode)

        await asyncio.sleep(self._delay(0.12))

        if cmd == "follow":
            if self._fault_channel is not None:
                return TeleopCommandResult(
                    ok=False, status="failed", code="NO_FRESH_INPUT", message="输入已超时, 无法跟随", seq=seq
                )
            mode_before = self.facts.mode
            self.facts.mode = "follow"
            for ch in CHANNELS:
                self.facts.lanes[ch]["arm"] = "armed"
            return self._emit_control(source=source, seq=seq, action="A", mode_before=mode_before)

        if cmd == "restore":
            mode_before = self.facts.mode
            self.facts.mode = "stand"
            return self._emit_control(source=source, seq=seq, action="X", mode_before=mode_before)

        if cmd == "publish_toggle":
            self.facts.publish = not self.facts.publish
            return self._emit_control(source=source, seq=seq, action="E")

        if cmd == "record_start":
            return self._emit_control(
                source=source, seq=seq, action="RECORD_START", extra={"request_id": uuid.uuid4().hex}
            )

        if cmd == "record_stop":
            return self._emit_control(source=source, seq=seq, action="RECORD_STOP")

        if cmd == "pn_calibrate":
            if self.facts.mode != "stand":
                self.facts.mode = "stand"
            self._cancel_calib()
            self._calib_task = asyncio.create_task(self._run_mock_calibration())
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

        return TeleopCommandResult(ok=False, status="failed", code="UNKNOWN_CMD", message=f"未知命令: {cmd}", seq=seq)

    async def _run_mock_calibration(self) -> None:
        try:
            for s in (3, 2, 1):
                self.facts.calib.phase = "countdown"
                self.facts.calib.pose = "V-Pose"
                self.facts.calib.countdown = s
                self.on_event("teleop_pn_calib", {"phase": "countdown", "pose": "V-Pose", "countdown": s})
                await asyncio.sleep(self._delay(0.5))
            for pct in (25, 50, 75, 100):
                self.facts.calib.phase = "collecting"
                self.facts.calib.pose = "B-Pose"
                self.facts.calib.countdown = None
                self.facts.calib.progress = pct
                self.on_event("teleop_pn_calib", {"phase": "collecting", "pose": "B-Pose", "progress": pct})
                await asyncio.sleep(self._delay(0.35))
            self.facts.calib.phase = "waiting"
            self.on_event("teleop_pn_calib", {"phase": "waiting", "pose": "B-Pose", "progress": 100})
            await asyncio.sleep(self._delay(0.4))
            self.facts.calib.phase = "done"
            self.on_event("teleop_pn_calib", {"phase": "done"})
        except asyncio.CancelledError:
            pass

    def _cancel_calib(self) -> None:
        if self._calib_task is not None and not self._calib_task.done():
            self._calib_task.cancel()
        self._calib_task = None


class MockPicoPcServiceManager(BasePicoPcServiceManager):
    """In-memory PC Service simulator for --mock mode and automated tests."""

    def __init__(
        self,
        service_dir: Path = Path("/opt/apps/roboticsservice"),
        *,
        initial_state: PicoServiceState = "stopped",
        installed: bool = True,
        pc_server_ips: tuple[str, ...] = ("192.168.31.100",),
        fail_start: bool = False,
    ) -> None:
        super().__init__(service_dir)
        self._installed = installed
        self._state: PicoServiceState = "not_installed" if not installed else initial_state
        self._managed = False
        self._ips = pc_server_ips
        self._fail_start = fail_start
        self.start_calls = 0
        self.check_calls = 0
        self._fact = self._make_fact()

    def _make_fact(self) -> PicoServiceFact:
        pids = (42420,) if self._state == "running" else ()
        if self._state == "running":
            msg = "PC Service 已启动 (模拟)" if self._managed else "PC Service 运行中 (模拟)"
        elif self._state == "not_installed":
            msg = f"未检测到 {self.service_dir / DEFAULT_BINARY_NAME}, 请按 README 安装 XRoboToolkit PC Service (.deb)."
        elif self._state == "failed":
            msg = "PC Service 启动失败 (模拟)"
        else:
            msg = "PC Service 未运行, 头显 XRoboToolkit 客户端将无法连接."
        return PicoServiceFact(
            installed=self._installed,
            state=self._state,
            managed_by_app=self._managed,
            pids=pids,
            service_dir=str(self.service_dir),
            pc_server_ips=self._ips,
            checked_at=_utc_iso(),
            message=msg,
        )

    async def check(self) -> PicoServiceFact:
        self.check_calls += 1
        self._fact = self._make_fact()
        return self._fact

    async def ensure_running(self) -> PicoServiceFact:
        self.start_calls += 1
        if not self._installed:
            self._state = "not_installed"
        elif self._state == "running":
            pass
        elif self._fail_start:
            self._state = "failed"
        else:
            self._state = "running"
            self._managed = True
        self._fact = self._make_fact()
        return self._fact
