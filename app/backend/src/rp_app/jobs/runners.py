"""B9 runners (backend/docs/data.md §5.2): transfer, replay_build and smooth.

Real mode runs rp_teleop's tools as child processes (killed with the backend via PR_SET_PDEATHSIG).
Mock mode reproduces their file outputs so the whole data flow runs without a robot or ROS: the
mock transfer uses `transfer.pull_one` itself against the mock robot directory.
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import re
import shutil
import signal
import sys
import time
from typing import TYPE_CHECKING, Any

from ..config import AppConfig
from ..library.adapter import expected_signature, sha256_file
from ..library.tools import REPLAY_SCRIPT_REL, REPLAY_VENV_REL, SMOOTH_SCRIPT_REL, load_transfer, replay_env_ready
from ..robotlink.recordings_ssh import MockRobotChannel, transfer_config
from .engine import ItemFailed, ItemHandle, Job, JobItem, RetryLater

if TYPE_CHECKING:
    from ..library.service import DataLibrary

logger = logging.getLogger(__name__)

PR_SET_PDEATHSIG = 1
_PERCENT = re.compile(rb"(\d{1,3})%")
_READ = re.compile(r"Read (\d+) messages \(([\d.]+)s\)")
UPPER_JOINTS = (
    "waist_roll_joint", "waist_yaw_joint",
    "left_shoulder_pitch_joint", "left_shoulder_roll_joint", "left_shoulder_yaw_joint", "left_elbow_joint",
    "left_wrist_roll_joint", "left_wrist_yaw_joint", "left_wrist_pitch_joint",
    "right_shoulder_pitch_joint", "right_shoulder_roll_joint", "right_shoulder_yaw_joint", "right_elbow_joint",
    "right_wrist_roll_joint", "right_wrist_yaw_joint", "right_wrist_pitch_joint",
)


def _child_setup() -> None:
    """Child dies with the backend (no orphans after a crash) and gets its own process group."""
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except OSError:
        pass
    os.setpgrp()


def replay_python(config: AppConfig) -> list[str]:
    """Same isolated environment replay_recording.sh uses (offline tools never see ROS or device SDKs)."""
    teleop = config.teleop_dir
    return [
        "env", "-u", "PYTHONPATH", "-u", "PYTHONHOME", "-u", "VIRTUAL_ENV", "PYTHONNOUSERSITE=1",
        f"UV_PROJECT_ENVIRONMENT={teleop / REPLAY_VENV_REL}",
        "uv", "run", "--project", str(teleop), "--python", "3.10", "--locked", "--no-default-groups", "--extra", "replay",
        "python", "-I",
    ]


class ChildProcess:
    """An asyncio child whose stdout is split on CR/LF (rsync progress uses CR)."""

    def __init__(self, argv: list[str], *, cwd: Path | None = None) -> None:
        self.argv = argv
        self.cwd = cwd
        self.proc: asyncio.subprocess.Process | None = None
        self.stderr_tail: list[str] = []

    async def run(self, on_line) -> int:
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=self.cwd, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, preexec_fn=_child_setup,
        )

        async def pump_out() -> None:
            assert self.proc and self.proc.stdout
            buf = b""
            while chunk := await self.proc.stdout.read(4096):
                buf += chunk
                parts = re.split(rb"[\r\n]", buf)
                buf = parts.pop()
                for line in parts:
                    if line.strip():
                        on_line(line)
            if buf.strip():
                on_line(buf)

        async def pump_err() -> None:
            assert self.proc and self.proc.stderr
            while line := await self.proc.stderr.readline():
                text = line.decode("utf-8", "replace").strip()
                if text:
                    self.stderr_tail = (self.stderr_tail + [text])[-20:]

        await asyncio.gather(pump_out(), pump_err())
        return await self.proc.wait()

    def signal(self, sig: int) -> None:
        if self.proc is not None and self.proc.returncode is None:
            try:
                os.killpg(self.proc.pid, sig)
            except ProcessLookupError:
                pass

    def last_error(self, default: str) -> str:
        for line in reversed(self.stderr_tail):
            if line and not line.startswith("Traceback"):
                return line
        return default


def _session(root: Path, session_id: str) -> dict[str, Any]:
    try:
        data = json.loads((root / "raw" / session_id / "session.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _duration(session: dict[str, Any]) -> float:
    try:
        return max(0.1, (int(session["closed_time_ns"]) - int(session["start_time_ns"])) / 1e9)
    except (KeyError, TypeError, ValueError):
        return 1.0


def _remove_output(transfer: Any, root: Path, kind: str, name: str) -> None:
    """Controlled removal of an incomplete or stale output directory under replay/ or processed/."""
    try:
        path = transfer.checked_path(root, kind, transfer.session_name(name))
    except ValueError:
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


# -- transfer -------------------------------------------------------------------------------


class TransferRunner:
    kind = "transfer"

    def __init__(self, config: AppConfig, library: DataLibrary, mock: MockRobotChannel | None) -> None:
        self.config = config
        self.library = library
        self.mock = mock
        self.transfer = load_transfer(config.teleop_dir)

    def wait_reason(self, job: Job, item: JobItem) -> str | None:
        ctx = self.library.context(self.library.remote.last)
        if ctx.gate:
            return "等待录制结束"
        if not self.library.remote.last.online:
            self.library.remote.invalidate()
            return "等待机器人连接"
        return None

    def cancelled_state(self) -> str:
        return "interrupted"

    async def run(self, handle: ItemHandle) -> str | None:
        name = handle.item.session_id
        root = self.config.local_recordings_dir
        handle.update("校验源端 SHA256", 0.0)
        try:
            if self.mock is not None:
                await self._run_mock(handle, name, root)
            else:
                await self._run_child(handle, name, root)
        finally:
            self.library.remote.invalidate()
            self.library.verifier.invalidate(name)
        return "完成"

    async def _run_mock(self, handle: ItemHandle, name: str, root: Path) -> None:
        mock = self.mock
        assert mock is not None
        transfer = self.transfer
        state = {"phase": "hash"}

        def progress(p: float) -> None:
            state["phase"] = "copy"
            handle.update(f"传输中 {int(p * 100)}%", p)

        def work() -> None:
            mock.cancel_event, mock.on_progress = handle.cancel_event, progress
            mock.on_copied = lambda: handle.update("校验中", 1.0)
            try:
                lock = transfer.transfer_lock(root)
                try:
                    lock.__enter__()
                except ValueError as exc:
                    raise RetryLater("等待其他回传完成 (本机录制目录被占用)") from exc
                try:
                    transfer.pull_one(mock, root, name)
                finally:
                    lock.__exit__(None, None, None)
            finally:
                mock.cancel_event, mock.on_progress, mock.on_copied = None, None, None

        try:
            await asyncio.to_thread(work)
        except RetryLater:
            raise
        except KeyboardInterrupt as exc:
            raise ItemFailed("interrupted", "已取消回传", "点击\"继续\"续传, 已传部分保留", stage_text="回传中断") from exc
        except Exception as exc:
            text = str(exc) or exc.__class__.__name__
            if "No route" in text or "returned non-zero" in text:
                raise ItemFailed("interrupted", "传输中断: 未连接到机器人", "检查网络后点击\"继续\"续传",
                                 stage_text="回传中断") from exc
            raise ItemFailed("failed", f"回传失败: {text}", "核对后点击\"继续\"重试, 已传部分保留", stage_text="回传失败") from exc

    def _config_file(self) -> Path:
        path = self.config.data_dir / "recording_transfer.web.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(transfer_config(self.config)), encoding="utf-8")
        return path

    async def _run_child(self, handle: ItemHandle, name: str, root: Path) -> None:
        cfg = transfer_config(self.config)
        script = self.config.teleop_dir / "src" / "rp_teleop" / "recording" / "transfer.py"
        child = ChildProcess([
            sys.executable if Path(sys.executable).exists() else "python3", "-I", str(script),
            "--config", str(self._config_file()), "--session", name, "--batch-mode",
            "--host", cfg["host"], "--port", str(cfg["port"]), "--remote-root", cfg["remote_root"],
            "--local-root", str(root),
        ])
        handle.on_cancel = lambda: child.signal(signal.SIGINT)

        def on_line(raw: bytes) -> None:
            text = raw.decode("utf-8", "replace")
            if "Checking source hashes" in text:
                handle.update("校验源端 SHA256", 0.0)
            elif "Downloading" in text:
                handle.update("传输中 0%", 0.0)
            elif "Verifying" in text:
                handle.update("校验中", 1.0)
            elif "Already present" in text or "Ready:" in text:
                handle.update("完成", 1.0)
            else:
                m = _PERCENT.search(raw)
                if m:
                    pct = min(100, int(m.group(1)))
                    handle.update(f"传输中 {pct}%", pct / 100)

        code = await child.run(on_line)
        if code == 0:
            return
        err = child.last_error("回传失败")
        if "Another transfer is using" in err:
            raise RetryLater("等待其他回传完成 (./record 正在使用录制目录)")
        if handle.cancelled or code == 130:
            raise ItemFailed("interrupted", "已取消回传", "点击\"继续\"续传, 已传部分保留", stage_text="回传中断")
        if "No space left" in err:
            raise ItemFailed("failed", "本机磁盘空间不足", "先清理缓存或旧数据后点击\"继续\"", code="NO_SPACE", stage_text="回传失败")
        raise ItemFailed("failed", err.removeprefix("Transfer failed: "), "检查网络后点击\"继续\"续传, 已传部分保留",
                         stage_text="回传失败")


# -- replay_build -----------------------------------------------------------------------------


class ReplayBuildRunner:
    kind = "replay_build"

    def __init__(self, config: AppConfig, library: DataLibrary, *, mock: bool, viewer_sessions, on_built, step_s: float = 0.25) -> None:
        self.config = config
        self.step_s = step_s
        self.library = library
        self.mock = mock
        self.viewer_sessions = viewer_sessions
        self.on_built = on_built
        self.transfer = load_transfer(config.teleop_dir)
        self.mock_hints: dict[str, Any] = {}
        self.last_error: dict[str, str] = {}

    def wait_reason(self, job: Job, item: JobItem) -> str | None:
        return None

    def cancelled_state(self) -> str:
        return "cancelled"

    async def run(self, handle: ItemHandle) -> str | None:
        name = handle.item.session_id
        root = self.config.local_recordings_dir
        raw = root / "raw" / name
        session = _session(root, name)
        if not raw.is_dir() or not session:
            raise ItemFailed("failed", "本机无原始数据", "请先回传", code="NO_RAW")
        if session.get("schema_version") != 6:
            raise ItemFailed("failed", f"旧版录制格式 (schema v{session.get('schema_version')}), 不支持离线回放", "—", code="LEGACY")
        if not self.mock and not replay_env_ready(self.config.teleop_dir):
            raise ItemFailed("failed", "离线回放环境未准备 (.venv-replay)", "请到设置页执行\"准备回放环境\"", code="REPLAY_ENV_MISSING")
        if name in self.viewer_sessions():
            raise ItemFailed("failed", "旧回放正在使用, 无法重建缓存", "先关闭回放后重新加载", code="VIEWER_LOCK")
        self.last_error.pop(name, None)
        handle.update("正在生成离线回放缓存", 0.0)
        try:
            lock = self.transfer.transfer_lock(root)
            lock.__enter__()
        except ValueError as exc:
            raise RetryLater("等待其他回传完成 (本机录制目录被占用)") from exc
        try:
            check = await asyncio.to_thread(self.library.verifier.verify, root, name, self.library.options)
            if check.valid:
                return "完成"
            # replay.py refuses an existing stale or incomplete output; remove it under the lock first.
            _remove_output(self.transfer, root, "replay", name)
            try:
                if self.mock:
                    await self._mock_build(handle, root, name, session)
                else:
                    await self._child_build(handle, root, name, session)
            except BaseException:
                _remove_output(self.transfer, root, "replay", name)
                raise
        finally:
            lock.__exit__(None, None, None)
            self.library.verifier.invalidate(name)
        self.on_built(name)
        return "完成"

    async def _child_build(self, handle: ItemHandle, root: Path, name: str, session: dict[str, Any]) -> None:
        total = _duration(session)
        child = ChildProcess([
            str(self.config.teleop_dir / REPLAY_SCRIPT_REL), str(root / "raw" / name),
            "--output", str(root / "replay" / name), "--save-only",
        ])
        handle.on_cancel = lambda: child.signal(signal.SIGTERM)

        def on_line(raw: bytes) -> None:
            m = _READ.search(raw.decode("utf-8", "replace"))
            if m:
                count, t = int(m.group(1)), float(m.group(2))
                handle.update(f"正在生成离线回放缓存 · 已读取 {count:,} 条消息", min(0.99, t / total))

        code = await child.run(on_line)
        if handle.cancelled:
            raise ItemFailed("cancelled", "已取消生成", "")
        if code != 0:
            err = child.last_error("回放缓存生成失败")
            self.last_error[name] = err
            if "No space left" in err:
                raise ItemFailed("failed", "本机磁盘空间不足", "先清理缓存或旧数据后重试", code="NO_SPACE")
            if "No such file" in err and ".venv-replay" in err or "uv: command not found" in err:
                raise ItemFailed("failed", "离线回放环境未准备 (.venv-replay)", "请到设置页执行\"准备回放环境\"", code="REPLAY_ENV_MISSING")
            raise ItemFailed("failed", err, "核对原始数据后重试", code="REPLAY_BUILD_FAILED")

    async def _mock_build(self, handle: ItemHandle, root: Path, name: str, session: dict[str, Any]) -> None:
        total_msgs = sum(int(v or 0) for v in (session.get("message_counts") or {}).values())
        steps = 12
        for i in range(1, steps + 1):
            if handle.cancelled:
                raise ItemFailed("cancelled", "已取消生成", "")
            await asyncio.sleep(self.step_s)
            handle.update(f"正在生成离线回放缓存 · 已读取 {int(total_msgs * i / steps):,} 条消息", i / steps)
        await asyncio.to_thread(write_mock_replay, root, name, session, self.library.options, self.mock_hints.get(name.rsplit("_", 1)[-1]) or {})


def write_mock_replay(root: Path, name: str, session: dict[str, Any], options: dict[str, Any], hint: dict[str, Any]) -> None:
    """A report.json + replay.rrd that pass the real cache validation (signature over the actual files)."""
    raw = root / "raw" / name
    out = root / "replay" / name
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(name)
    dur = _duration(session)
    start, end = int(session.get("start_time_ns") or 0), int(session.get("closed_time_ns") or 0)
    tweaks = hint.get("tweaks") or {}
    topics, videos = {}, {}
    for topic in session.get("topics") or []:
        count = int((session.get("message_counts") or {}).get(topic) or 0)
        tw = tweaks.get(topic) or {}
        hz = count / dur if count else 0
        topics[topic] = {
            "count": count, "first_time_ns": start + 20_000_000 if count else None, "last_time_ns": end - 30_000_000 if count else None,
            "rate_hz": round(hz, 2) if count else None,
            "max_interval_ms": tw.get("max_interval_ms", round((1000 / hz) * (1.6 + rng.random()), 1)) if count else None,
            "gaps_over_threshold": tw.get("gaps", 0), "duplicate_receive_times": 0,
            "sequence_missing": tw.get("seq", 0) if topic.startswith("/ego/") else 0,
            "sequence_nonincreasing": 0, "device_time_nonincreasing": 0,
            "nonfinite_values": {"position": tw["nonfinite"]} if tw.get("nonfinite") else {},
        }
        if topic.endswith("/video"):
            videos[topic] = {"packets": count, "frames": max(0, count - int(tw.get("drop_frames", 0))), "source_sizes": [[1280, 720]]}
    rrd = out / "replay.rrd"
    rrd.write_bytes(hashlib.sha256(f"{name}:{time.time()}".encode()).digest() * (2048 + rng.randrange(2048)))
    report = {
        "status": "complete", "signature": expected_signature(raw, options), "source": str(raw), "session": session,
        "warnings": list(hint.get("warnings") or []), "topics": topics, "videos": videos,
        "timeline": "MCAP receive time; no physical clock synchronization",
        "start_time_ns": start, "end_time_ns": end, "duration_s": dur,
        "message_count": sum(t["count"] for t in topics.values()),
        "rrd_bytes": rrd.stat().st_size, "rrd_sha256": sha256_file(rrd),
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# -- smooth -------------------------------------------------------------------------------------


def derived_name(session_id: str, sigma: float) -> str:
    s = int(sigma) if float(sigma).is_integer() else sigma
    return f"{session_id}_upper_gaussian{s}ms"


class SmoothRunner:
    kind = "smooth"

    def __init__(self, config: AppConfig, library: DataLibrary, *, mock: bool, step_s: float = 0.25) -> None:
        self.config = config
        self.library = library
        self.mock = mock
        self.step_s = step_s

    def wait_reason(self, job: Job, item: JobItem) -> str | None:
        return None

    def cancelled_state(self) -> str:
        return "cancelled"

    async def run(self, handle: ItemHandle) -> str | None:
        name = handle.item.session_id
        root = self.config.local_recordings_dir
        sigma = float(handle.job.options["sigma_ms"])
        gap = float(handle.job.options["gap_ms"])
        out_name = derived_name(name, sigma)
        out = root / "processed" / out_name
        if out.exists():
            raise ItemFailed("failed", "已存在同参数派生版本", "先清理该派生或换一个 sigma", code="EXISTS")
        (root / "processed").mkdir(parents=True, exist_ok=True)
        handle.update("平滑处理中", 0.0)
        try:
            if self.mock:
                await self._mock(handle, root, name, out, sigma, gap)
            else:
                await self._child(handle, root, name, out, sigma, gap)
        except BaseException:
            _remove_output(load_transfer(self.config.teleop_dir), root, "processed", out_name)
            raise
        self.library.records.register_derived(out_name, name, "smooth", f"processed/{out_name}", {"sigma_ms": sigma, "gap_ms": gap})
        return "完成"

    async def _child(self, handle: ItemHandle, root: Path, name: str, out: Path, sigma: float, gap: float) -> None:
        child = ChildProcess([
            *replay_python(self.config), str(self.config.teleop_dir / SMOOTH_SCRIPT_REL), str(root / "raw" / name), str(out),
            "--sigma-ms", str(sigma), "--gap-ms", str(gap),
        ])
        handle.on_cancel = lambda: child.signal(signal.SIGTERM)
        code = await child.run(lambda _line: None)
        if handle.cancelled:
            raise ItemFailed("cancelled", "已取消平滑", "")
        if code != 0:
            raise ItemFailed("failed", child.last_error("平滑处理失败"), "核对原始数据后重试", code="SMOOTH_FAILED")

    async def _mock(self, handle: ItemHandle, root: Path, name: str, out: Path, sigma: float, gap: float) -> None:
        for i in range(1, 11):
            if handle.cancelled:
                raise ItemFailed("cancelled", "已取消平滑", "")
            await asyncio.sleep(self.step_s)
            handle.update(f"平滑处理中 {i * 10}%", i / 10)
        await asyncio.to_thread(write_mock_smoothing, root / "raw" / name, out, sigma, gap)


def write_mock_smoothing(source: Path, out: Path, sigma: float, gap: float) -> None:
    """Same layout smooth_recording.py writes: copied bag, session.json with `processing`, smoothing_report.json."""
    shutil.copytree(source, out)
    session = json.loads((source / "session.json").read_text(encoding="utf-8"))
    rng = random.Random(f"{source.name}:{sigma}")
    joints = []
    for joint in UPPER_JOINTS:
        raw = 0.02 + rng.random() * 0.03
        joints.append({
            "joint": joint, "rms_change_rad": 0.004 + rng.random() * 0.008, "max_change_rad": 0.02 + rng.random() * 0.02,
            "raw_max_step_rad": raw * 3, "smooth_max_step_rad": raw * 1.5,
            "raw_rms_step_rad": raw, "smooth_rms_step_rad": raw * (0.32 + rng.random() * 0.18),
        })
    report = {
        "status": "complete", "source": str(source), "method": "symmetric Gaussian, timestamp-weighted, truncated at 4 sigma",
        "sigma_ms": sigma, "gap_ms": gap, "topic": "/tracking/current_reference",
        "duration_s": _duration(session), "joints": joints,
    }
    session.update(session_id=out.name, path=str(out), processing={k: report[k] for k in ("source", "method", "sigma_ms", "gap_ms", "topic")})
    (out / "session.json").write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
    (out / "smoothing_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

