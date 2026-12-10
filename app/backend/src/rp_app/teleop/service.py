"""B3 Teleop service: subprocess lifecycle, Grade-A stdin bridge, receipt matching, and mock adapter."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Any, Awaitable, Callable
import uuid

from ..config import AppConfig
from ..store.overlays import OverlayResult, build_teleop_overlay
from .parser import CHANNELS, ParsedEvent, TeleopFacts, TeleopLogParser
from .telemetry import PerformanceTelemetryReader


KEY_MAP: dict[str, bytes] = {
    "follow": b"a",
    "restore": b"x",
    "publish_toggle": b"e",
    "record_start": b"b",
    "record_stop": b"s",
    "pn_calibrate": b"c",
    "pn_capture_start": b"n",
    "pn_capture_stop": b"f",
    "pn_hand_reset": b"r",
    "hw_lock": b"{",
    "hw_unlock": b"}",
}
ESC_BYTE = b"\x1b"
STOP_ESCALATION = ((5.0, signal.SIGINT), (3.0, signal.SIGTERM), (2.0, signal.SIGKILL))
COMMAND_SPACING_S = 0.045  # >= 2 ticks at 50 Hz so commands never collide in one batch.


def _set_pdeathsig() -> None:
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)
    except (OSError, AttributeError):
        pass


def _probe_evdev_device(needle: str) -> bool:
    """Return True if a readable /dev/input/event* device matches needle (best effort)."""
    input_dir = Path("/sys/class/input")
    if not input_dir.is_dir():
        return False
    lower = needle.lower()
    for entry in input_dir.glob("event*"):
        name_file = entry / "device" / "name"
        dev_node = Path("/dev/input") / entry.name
        try:
            if name_file.is_file() and lower in name_file.read_text(encoding="utf-8", errors="ignore").lower():
                if os.access(dev_node, os.R_OK):
                    return True
        except OSError:
            continue
    return False


@dataclass
class TeleopCommandResult:
    ok: bool
    status: str  # confirmed | failed
    code: str = ""
    message: str = ""
    seq: int | None = None


class BaseTeleopService:
    """Common interface for B3 TeleopService and MockTeleopService."""

    def __init__(self, on_event: Callable[[str, dict[str, Any]], None]) -> None:
        self.on_event = on_event
        self.status: str = "stopped"  # stopped | starting | running | stopping | failed
        self.device: str | None = None
        self.task_name: str | None = None
        self.run_id: str | None = None
        self.config_hash: str | None = None
        self.transition_ms: int = 2000
        self.preview_port: int | None = None
        self.facts = TeleopFacts()
        self.last_error: str = ""

    @property
    def active(self) -> bool:
        return self.status in ("starting", "running", "stopping")

    def telemetry_channels(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def start(
        self,
        *,
        device: str,
        task: str,
        publish: bool,
        dds_profile: Path | None = None,
    ) -> OverlayResult | None:
        raise NotImplementedError

    async def stop(self, *, recording_active: bool = False, force: bool = False) -> None:
        raise NotImplementedError

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        raise NotImplementedError

    async def publish_set(self, enabled: bool) -> TeleopCommandResult:
        if self.facts.publish == enabled:
            return TeleopCommandResult(ok=True, status="confirmed", message="发布许可已处于目标状态")
        return await self.send_command("publish_toggle")

    async def set_hardware_controls(self, unlocked: bool) -> TeleopCommandResult:
        if self.facts.hardware_controls_unlocked == unlocked:
            return TeleopCommandResult(ok=True, status="confirmed", message="硬件控制门禁已处于目标状态")
        return await self.send_command("hw_unlock" if unlocked else "hw_lock")

    async def shutdown(self) -> None:
        await self.stop(recording_active=False, force=True)


class TeleopService(BaseTeleopService):
    """Real Grade-A subprocess bridge to rp_teleop."""

    def __init__(
        self,
        config: AppConfig,
        on_event: Callable[[str, dict[str, Any]], None],
        *,
        command_factory: Callable[[str, OverlayResult, list[str]], tuple[list[str], Path]] | None = None,
    ) -> None:
        super().__init__(on_event)
        self.config = config
        self._command_factory = command_factory
        self._parser = TeleopLogParser(self.facts)
        self._telemetry = PerformanceTelemetryReader(stale_s=config.telemetry_stale_s)
        self._proc: subprocess.Popen[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._exited = asyncio.Event()
        self._ready = asyncio.Event()
        self._cmd_lock = asyncio.Lock()
        self._last_cmd_mono = 0.0
        self._sent_seq = 0
        self._waiters: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._log_fh: Any = None
        self._we_stopped = False

    def telemetry_channels(self) -> list[dict[str, Any]]:
        connected = self.status == "running"
        return self._telemetry.read(self.facts.effective_lanes(), connected=connected)

    async def start(
        self,
        *,
        device: str,
        task: str,
        publish: bool,
        dds_profile: Path | None = None,
    ) -> OverlayResult:
        if self.active:
            await self.stop(force=True)
        self._loop = asyncio.get_running_loop()
        overlays_root = self.config.data_dir / "overlays"
        perf_dir = self.config.data_dir / "logs" / "performance"
        overlay = build_teleop_overlay(
            teleop_dir=self.config.teleop_dir,
            overlays_root=overlays_root,
            device=device,
            task=task,
            performance_dir=perf_dir,
        )
        flags = ["--recording", "--hardware-gate"]
        if publish:
            flags.append("--publish")
        if _probe_evdev_device("DJ-06") or _probe_evdev_device("DJ06"):
            flags.append("--dj06")
        if _probe_evdev_device("Xbox") or _probe_evdev_device("X-Box"):
            flags.append("--gamepad")

        if self._command_factory is not None:
            argv, cwd = self._command_factory(device, overlay, flags)
        else:
            argv, cwd = self._build_real_command(device, overlay, flags)

        env = self._build_clean_env(dds_profile)

        self.device = device
        self.task_name = task
        self.run_id = f"run_{uuid.uuid4().hex[:10]}"
        self.config_hash = overlay.config_hash
        self.transition_ms = overlay.transition_ms
        self.preview_port = overlay.preview_port
        self.facts = TeleopFacts(publish=publish)
        self._parser = TeleopLogParser(self.facts)
        self._telemetry.set_dir(overlay.performance_dir)
        self._sent_seq = 0
        self._waiters.clear()
        self._exited = asyncio.Event()
        self._ready = asyncio.Event()
        self._we_stopped = False
        self.status = "starting"
        self.last_error = ""

        log_dir = self.config.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / time.strftime(f"teleop_%Y%m%d_%H%M%S_{device}.log")
        self._log_fh = log_path.open("a", encoding="utf-8")

        try:
            self._proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
                preexec_fn=_set_pdeathsig,
            )
        except OSError as exc:
            self.status = "failed"
            self.last_error = f"无法启动遥操进程: {exc}"
            self._close_log()
            self.on_event("teleop_status", {"status": self.status, "error": self.last_error})
            raise RuntimeError(self.last_error) from exc

        threading.Thread(
            target=self._reader_thread,
            args=(self._proc,),
            name=f"rp-teleop-reader-{device}",
            daemon=True,
        ).start()
        self.on_event("teleop_status", {"status": self.status, "device": device, "run_id": self.run_id})

        try:
            await asyncio.wait_for(self._wait_ready_or_exit(), timeout=60.0)
        except asyncio.TimeoutError as exc:
            self.last_error = "遥操进程启动超时 (60 秒)"
            await self.stop(force=True)
            self.status = "failed"
            self.on_event("teleop_status", {"status": self.status, "error": self.last_error})
            raise RuntimeError(self.last_error) from exc

        if self.status != "running":
            raise RuntimeError(self.last_error or "遥操进程启动失败")
        return overlay

    async def _wait_ready_or_exit(self) -> None:
        ready_task = asyncio.create_task(self._ready.wait())
        exit_task = asyncio.create_task(self._exited.wait())
        done, pending = await asyncio.wait({ready_task, exit_task}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()

    def _build_real_command(self, device: str, overlay: OverlayResult, flags: list[str]) -> tuple[list[str], Path]:
        extras = ["--extra", "pn", "--extra", "dexpilot"] if device == "pnlink" else ["--extra", "gmr"]
        ros_env = self.config.teleop_dir / "scripts" / "ros_environment.sh"
        script = (
            f'set -euo pipefail; '
            f'source "{ros_env}"; '
            f'rp_source_ros "{self.config.teleop_dir}"; '
            f'exec uv run --locked --inexact {" ".join(extras)} '
            f'python -m rp_teleop --config "{overlay.config_path}" '
            + " ".join(flags)
        )
        return ["bash", "-c", script], self.config.teleop_dir

    def _build_clean_env(self, dds_profile: Path | None) -> dict[str, str]:
        env = dict(os.environ)
        venv = env.pop("VIRTUAL_ENV", None)
        if venv:
            prefix = str(Path(venv).resolve())
            env["PATH"] = os.pathsep.join(
                p for p in env.get("PATH", "").split(os.pathsep) if not str(Path(p).resolve()).startswith(prefix)
            )
        for key in ("PYTHONHOME", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"):
            env.pop(key, None)
        env["NO_COLOR"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ROS_DOMAIN_ID"] = self.config.robot.domain_id
        env["ROS_LOCALHOST_ONLY"] = "0"
        env["RMW_IMPLEMENTATION"] = self.config.robot.rmw_implementation
        if self.config.capture_setup:
            env["CAPTURE_SETUP"] = self.config.capture_setup
        if dds_profile is not None:
            env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(dds_profile)
        elif "FASTRTPS_DEFAULT_PROFILES_FILE" not in env:
            default_dds = self.config.teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml"
            if default_dds.is_file():
                env["FASTRTPS_DEFAULT_PROFILES_FILE"] = str(default_dds)
        return env

    async def stop(self, *, recording_active: bool = False, force: bool = False) -> None:
        if recording_active and not force:
            raise RuntimeError("RECORDING_ACTIVE")
        proc = self._proc
        if proc is None:
            self.status = "stopped"
            return
        self._we_stopped = True
        self.status = "stopping"
        self.on_event("teleop_status", {"status": self.status})
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write(ESC_BYTE)
                proc.stdin.flush()
        except OSError:
            pass
        for timeout_s, sig in STOP_ESCALATION:
            try:
                await asyncio.wait_for(self._exited.wait(), timeout=timeout_s)
                break
            except asyncio.TimeoutError:
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    pass
        await self._exited.wait()
        self.status = "stopped"
        self.on_event("teleop_status", {"status": self.status})

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        if self.status != "running" or self._proc is None or self._proc.stdin is None:
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程未运行")
        key_bytes = KEY_MAP.get(cmd)
        if key_bytes is None:
            return TeleopCommandResult(ok=False, status="failed", code="UNKNOWN_CMD", message=f"未知遥操命令: {cmd}")

        async with self._cmd_lock:
            if cmd == "pn_calibrate" and self.facts.mode != "stand":
                restore_res = await self._write_and_wait(KEY_MAP["restore"], timeout_s=3.0)
                if not restore_res.ok:
                    return restore_res
            return await self._write_and_wait(key_bytes, timeout_s=float(kwargs.get("timeout_s", 3.0)))

    async def _write_and_wait(self, key_bytes: bytes, *, timeout_s: float) -> TeleopCommandResult:
        now = time.monotonic()
        wait_gap = COMMAND_SPACING_S - (now - self._last_cmd_mono)
        if wait_gap > 0:
            await asyncio.sleep(wait_gap)

        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程已退出")

        self._sent_seq += 1
        expected_seq = self._sent_seq
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._waiters[expected_seq] = fut

        try:
            proc.stdin.write(key_bytes)
            proc.stdin.flush()
            self._last_cmd_mono = time.monotonic()
        except OSError as exc:
            self._waiters.pop(expected_seq, None)
            return TeleopCommandResult(ok=False, status="failed", code="STDIN_ERROR", message=f"发送按键失败: {exc}")

        try:
            event = await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            self._waiters.pop(expected_seq, None)
            return TeleopCommandResult(ok=False, status="failed", code="TIMEOUT", message="等待遥操确认超时", seq=expected_seq)

        if not event.get("ok"):
            return TeleopCommandResult(
                ok=False,
                status="failed",
                code="REJECTED",
                message=str(event.get("result") or "遥操拒绝命令"),
                seq=expected_seq,
            )
        if event.get("action") == "A":
            lanes = event.get("lanes") or {}
            if lanes and not any(v == "armed" for v in lanes.values()):
                return TeleopCommandResult(
                    ok=False,
                    status="failed",
                    code="NO_FRESH_INPUT",
                    message="所有输入通路无有效数据, 无法进入跟随",
                    seq=expected_seq,
                )
        return TeleopCommandResult(ok=True, status="confirmed", message=str(event.get("result") or "applied"), seq=expected_seq)

    def _reader_thread(self, proc: subprocess.Popen[bytes]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if self._loop is not None:
                    self._loop.call_soon_threadsafe(self._on_stdout_line, line)
            code = proc.wait()
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._on_process_exit, code)
        except RuntimeError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _on_stdout_line(self, line: str) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.write(f"{time.strftime('%H:%M:%S')} {line}\n")
                self._log_fh.flush()
            except OSError:
                pass
        parsed = self._parser.feed(line)
        for ev in parsed:
            if ev.kind == "control" and ev.data.get("source") == "keyboard":
                seq = ev.data.get("seq")
                fut = self._waiters.pop(seq, None)
                if fut is not None and not fut.done():
                    fut.set_result(ev.data)
            if ev.kind == "worker_ready":
                if self.status == "starting" and all(self.facts.workers.values()):
                    self.status = "running"
                    self._ready.set()
                    self.on_event("teleop_status", {"status": "running", "device": self.device})
            self.on_event(f"teleop_{ev.kind}", ev.data)

    def _on_process_exit(self, code: int) -> None:
        for fut in self._waiters.values():
            if not fut.done():
                fut.set_result({"ok": False, "result": "遥操进程已退出"})
        self._waiters.clear()
        self._proc = None
        self._close_log()
        if self._we_stopped or code == 0:
            self.status = "stopped"
        else:
            self.status = "failed"
            self.last_error = f"遥操进程异常退出 (exit={code})"
        self._exited.set()
        self.on_event("teleop_status", {"status": self.status, "exit_code": code, "error": self.last_error})

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None


class MockTeleopService(BaseTeleopService):
    """Hardware-free B3 adapter for --mock mode and automated tests (no business logic here)."""

    def __init__(self, on_event: Callable[[str, dict[str, Any]], None], *, fast: bool = False) -> None:
        super().__init__(on_event)
        self.fast = fast
        self._tasks: set[asyncio.Task[None]] = set()
        self._seq = 0
        self._calib_task: asyncio.Task[None] | None = None
        self._fault_channel: str | None = None

    def _delay(self, seconds: float) -> float:
        return min(seconds, 0.03) if self.fast else seconds

    def telemetry_channels(self) -> list[dict[str, Any]]:
        connected = self.status == "running"
        out: list[dict[str, Any]] = []
        base_hz = {"body": 50.0, "left": 50.0, "right": 50.0}
        labels = {"body": "身体", "left": "左手", "right": "右手"}
        for ch in CHANNELS:
            if not connected:
                out.append({"ch": ch, "name": labels[ch], "state": "na", "hz": None, "age_ms": None})
            elif self._fault_channel == ch:
                out.append({"ch": ch, "name": labels[ch], "state": "stale", "hz": 0.0, "age_ms": 620})
            else:
                out.append({"ch": ch, "name": labels[ch], "state": "live", "hz": base_hz[ch], "age_ms": 11})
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
        for worker in ("source", "body", "left", "right"):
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

    async def send_command(self, cmd: str, **kwargs: Any) -> TeleopCommandResult:
        if self.status != "running":
            return TeleopCommandResult(ok=False, status="failed", code="TELEOP_NOT_RUNNING", message="遥操进程未运行")
        self._seq += 1
        seq = self._seq
        source = str(kwargs.get("source") or "keyboard")
        if cmd in ("hw_lock", "hw_unlock"):
            self.facts.hardware_controls_unlocked = cmd == "hw_unlock"
            self.on_event("teleop_control", {
                "source": source,
                "seq": seq,
                "action": "HW_UNLOCK" if self.facts.hardware_controls_unlocked else "HW_LOCK",
                "ok": True,
                "mode_before": self.facts.mode,
                "mode": self.facts.mode,
                "publish": self.facts.publish,
            })
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)
        await asyncio.sleep(self._delay(0.12))

        if cmd == "follow":
            if self._fault_channel is not None:
                return TeleopCommandResult(ok=False, status="failed", code="NO_FRESH_INPUT", message="输入已超时, 无法跟随", seq=seq)
            mode_before = self.facts.mode
            self.facts.mode = "follow"
            for ch in CHANNELS:
                self.facts.lanes[ch]["arm"] = "armed"
            self.on_event("teleop_control", {"source": source, "seq": seq, "action": "A", "ok": True, "mode_before": mode_before, "mode": "follow", "publish": self.facts.publish})
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

        if cmd == "restore":
            mode_before = self.facts.mode
            self.facts.mode = "stand"
            self.on_event("teleop_control", {"source": source, "seq": seq, "action": "X", "ok": True, "mode_before": mode_before, "mode": "stand", "publish": self.facts.publish})
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

        if cmd == "publish_toggle":
            self.facts.publish = not self.facts.publish
            self.on_event("teleop_control", {"source": source, "seq": seq, "action": "E", "ok": True, "mode": self.facts.mode, "publish": self.facts.publish})
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

        if cmd == "record_start":
            self.on_event("teleop_control", {
                "source": source, "seq": seq, "action": "RECORD_START", "ok": True,
                "mode": self.facts.mode, "publish": self.facts.publish, "request_id": uuid.uuid4().hex,
            })
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

        if cmd == "record_stop":
            self.on_event("teleop_control", {"source": source, "seq": seq, "action": "RECORD_STOP", "ok": True, "mode": self.facts.mode, "publish": self.facts.publish})
            return TeleopCommandResult(ok=True, status="confirmed", seq=seq)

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
