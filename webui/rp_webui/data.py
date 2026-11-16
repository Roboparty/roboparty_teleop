"""Data-management service; production operations are isolated in a POSIX worker."""
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

from . import modes

WEBUI_DIR = Path(__file__).resolve().parents[1]


def _viewer_ready_local(url):
    try:
        from urllib.request import urlopen
        with urlopen(url, timeout=.4) as response:
            return 200 <= response.status < 400
    except Exception:
        return False


def _is_posix():
    return os.name == "posix"


def _now():
    return int(time.time() * 1000)


def _session(value):
    import re
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise ValueError("录制名称无效")
    return value


class ReplayError(RuntimeError):
    """Operator-facing diagnostic, with raw subprocess output kept in the log."""
    def __init__(self, code, log_path):
        messages = {
            "cache_conflict": "回放缓存与当前数据或选项不匹配：请确认后使用“清缓存”，再重新回放；原始录制不会被清除",
            "rrd_incompatible": "回放缓存无法由当前 Rerun 解码：请确认后清理缓存并重新回放；若仍失败，请检查回放环境",
            "decoder_missing": "回放校验工具不可用：请检查独立回放环境中的 Rerun 安装",
            "prepare_failed": "回放准备失败：请检查录制格式、完整性及回放环境",
            "viewer_timeout": "Viewer 未在期限内就绪",
            "worker_exited": "回放 worker 在 Viewer 就绪前退出",
        }
        self.log_path = str(log_path) if log_path else None
        message = messages.get(code, messages["prepare_failed"])
        super().__init__(message + (f"；日志：{self.log_path}" if self.log_path else ""))


class DataService:
    def __init__(self, jobs, emit, *, mock=False):
        self.jobs, self.emit, self.mock = jobs, emit, mock
        self._lock = asyncio.Lock()
        self._busy = None
        self._token_plans = {}
        self._state = {
            "busy": False, "operation": None,
            "robot": {"rows": [], "updated_at": None, "error": None, "stale": True},
            "local": {"rows": [], "updated_at": None, "error": None, "stale": True},
            "replay": {"status": "stopped", "url": None, "name": None},
        }
        sample = {"name": "20260101_120000_demo", "status": "saved", "start_time_ns": 1767268800000000000,
                  "duration_s": 12.5, "bytes": 1024, "mock": True}
        self._mock_local_rows = [dict(sample)]
        self._mock_remote_rows = [dict(sample)]
        self._mock_cache = {sample["name"]: {"bytes": 512, "fingerprint": "mock-cache-v1"}}
        self._mock_viewer = None
        self._replay_generation = 0
        self._replay_monitor = None
        self._replay_proc = None
        self._root = None
        self._replay_worker = None

    def snapshot(self):
        result = json.loads(json.dumps(self._state))
        result["busy"] = bool(self._busy)
        result["operation"] = self._busy
        result["tokens"] = 0
        return result

    async def _paths(self):
        runtime = Path(modes.RUNTIME_DIR)
        runtime.mkdir(parents=True, exist_ok=True)
        if runtime.is_symlink():
            raise RuntimeError("不安全的 runtime 路径")
        nonce = secrets.token_hex(16)
        return runtime / f"data-{nonce}.json", runtime / f"data-{nonce}.result.json"

    def _request(self, path, payload):
        config = modes.TELEOP_DIR / "configs/recording_transfer.json"
        data = {**payload, "teleop_dir": str(modes.TELEOP_DIR), "config": str(config)}
        with path.open("x", encoding="utf-8") as stream:
            json.dump(data, stream)

    async def _call_worker(self, payload, timeout=120):
        if self.mock:
            raise RuntimeError("mock worker is not a production command")
        if not _is_posix():
            raise RuntimeError("生产数据管理仅支持 POSIX；请使用 mock 模式")
        input_path, result_path = await self._paths()
        self._request(input_path, payload)
        try:
            try:
                command = await self.jobs.run_command([sys.executable, str(WEBUI_DIR / "rp_webui/data_worker.py"),
                    "--input", str(input_path), "--result", str(result_path)], cwd=str(WEBUI_DIR),
                    timeout=timeout, log_name="data")
            except Exception as exc:
                from .jobs import CommandTimeout
                if isinstance(exc, CommandTimeout):
                    raise
                log_path = getattr(exc, "log_path", None)
                raise RuntimeError(f"数据 worker 执行失败{f'；日志：{log_path}' if log_path else ''}") from exc
            if command.returncode != 0:
                raise RuntimeError(f"数据 worker 执行失败；日志：{command.log_path}")
            if not result_path.is_file() or result_path.is_symlink():
                raise RuntimeError(f"数据 worker 未返回结构化结果；日志：{command.log_path}")
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
                result["log_path"] = str(command.log_path)
                return result
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"数据 worker 结果无效；日志：{command.log_path}") from exc
        finally:
            input_path.unlink(missing_ok=True)
            result_path.unlink(missing_ok=True)

    async def _start_replay_process(self, payload):
        input_path, result_path = await self._paths()
        self._request(input_path, payload)
        self._replay_input, self._replay_result = input_path, result_path
        self._replay_worker = await self.jobs.spawn([sys.executable,
            str(WEBUI_DIR / "rp_webui/data_worker.py"), "--input", str(input_path),
            "--result", str(result_path)], cwd=str(WEBUI_DIR), log_name="data-replay")
        return input_path, result_path, self._replay_worker

    async def refresh(self, location="local"):
        if location == "remote":
            location = "robot"
        if location not in ("local", "robot"):
            raise ValueError("未知数据位置")
        slot = self._state[location]
        async with self._lock:
            if self._busy:
                raise RuntimeError("数据正在操作")
            try:
                if self.mock:
                    rows = [dict(r) for r in (self._mock_remote_rows if location == "robot" else
                        [*self._mock_local_rows, *({"name": name, "status": "cache-only", "start_time_ns": 0,
                         "duration_s": None, "bytes": cache["bytes"], "mock": True}
                         for name, cache in self._mock_cache.items() if not any(row["name"] == name for row in self._mock_local_rows))])]
                else:
                    result = await self._call_worker({"op": "refresh", "location": location})
                    rows = result["rows"]
                rows = [dict(row, start_time_ms=(int(row.get("start_time_ns") or 0) // 1_000_000)) for row in rows]
                slot.update(rows=rows, updated_at=_now(), error=None, stale=False)
            except asyncio.CancelledError:
                slot.update(stale=True)
                raise
            except Exception as exc:
                slot.update(error=str(exc), stale=True)
                self.emit("state", None)
                raise
            self.emit("state", None)
            return self.snapshot()

    async def download(self, name):
        name = _session(name)
        if self._busy:
            raise RuntimeError("数据正在操作")
        if self.mock:
            if not any(row["name"] == name for row in self._mock_remote_rows):
                raise ValueError("找不到模拟机器人录制")
            self._mock_local_rows = [r for r in self._mock_local_rows if r["name"] != name]
            self._mock_local_rows.append(next(dict(r) for r in self._mock_remote_rows if r["name"] == name))
            self.emit("state", None)
            return {"downloaded": name, "mock": True}
        async with self._lock:
            if self._busy:
                raise RuntimeError("数据正在操作")
            self._busy = "download"
            self.emit("state", None)
            try:
                return await self._call_worker({"op": "download", "location": "robot", "name": name}, timeout=3600)
            finally:
                self._busy = None
                self.emit("state", None)

    async def delete_preview(self, client, location, name, cache_only=False):
        if location == "remote":
            location = "robot"
        if location not in ("local", "robot") or (cache_only and location != "local"):
            raise ValueError("删除范围无效")
        name = _session(name)
        async with self._lock:
            if self._busy:
                raise RuntimeError("数据正在操作")
            if self.mock:
                rows = self._mock_remote_rows if location == "robot" else self._mock_local_rows
                if cache_only:
                    cache = self._mock_cache.get(name)
                    if not cache:
                        raise ValueError("找不到模拟回放缓存")
                    plan = {"name": name, "cache_only": True, "entries": [{"path": f"replay/{name}",
                        "bytes": cache["bytes"], "fingerprint": cache["fingerprint"]}]}
                else:
                    row = next((r for r in rows if r["name"] == name), None)
                    if row is None:
                        raise ValueError("找不到模拟录制")
                    entries = [{"path": f"raw/{name}", "bytes": row["bytes"], "fingerprint": "mock-raw-v1"}]
                    if location == "local" and name in self._mock_cache:
                        entries.append({"path": f"replay/{name}", **self._mock_cache[name]})
                    plan = {"name": name, "cache_only": False, "entries": entries}
                identity = {"mock": True, "location": location}
            else:
                result = await self._call_worker({"op": "preview", "location": location, "name": name,
                                                  "cache_only": bool(cache_only)})
                plan, identity = result["plan"], result["config_id"]
            self._token_plans = {key: value for key, value in self._token_plans.items()
                                 if value["expires"] >= time.monotonic() and value["client"] != str(client)}
            token = secrets.token_urlsafe(32)
            self._token_plans[token] = {"client": str(client), "location": location, "name": name,
                "cache_only": bool(cache_only), "plan": plan, "identity": identity,
                "expires": time.monotonic() + 300}
            return {"token": token, "plan": plan, "location": location, "expires_in": 300}

    async def delete_confirm(self, client, token):
        async with self._lock:
            if self._busy:
                raise RuntimeError("数据正在操作")
            saved = self._token_plans.get(str(token))
            if not saved or saved["client"] != str(client) or saved["expires"] < time.monotonic():
                raise ValueError("删除确认已过期或无效，请重新预览")
            del self._token_plans[str(token)]
            if self.mock:
                if saved["cache_only"]:
                    cache = self._mock_cache.get(saved["name"])
                    current = None if not cache else {"name": saved["name"], "cache_only": True, "entries": [{
                        "path": f"replay/{saved['name']}", "bytes": cache["bytes"], "fingerprint": cache["fingerprint"]}]}
                    if current != saved["plan"]:
                        raise ValueError("数据已变化，请重新预览")
                    del self._mock_cache[saved["name"]]
                else:
                    rows = self._mock_remote_rows if saved["location"] == "robot" else self._mock_local_rows
                    current = next((r for r in rows if r["name"] == saved["name"]), None)
                    if current is None or current["bytes"] != saved["plan"]["entries"][0]["bytes"]:
                        raise ValueError("数据已变化，请重新预览")
                    expected_entries = [{"path": f"raw/{saved['name']}", "bytes": current["bytes"], "fingerprint": "mock-raw-v1"}]
                    if saved["location"] == "local" and saved["name"] in self._mock_cache:
                        expected_entries.append({"path": f"replay/{saved['name']}", **self._mock_cache[saved["name"]]})
                    if expected_entries != saved["plan"]["entries"]:
                        raise ValueError("数据已变化，请重新预览")
                    rows.remove(current)
                    if saved["location"] == "local":
                        self._mock_cache.pop(saved["name"], None)
                result = {"deleted": saved["name"], "mock": True}
            else:
                result = await self._call_worker({"op": "delete", "location": saved["location"],
                    "plan": saved["plan"], "config_id": saved["identity"]})
            self.emit("state", None)
            return result

    async def _stop_replay_process(self):
        process, self._replay_worker = self._replay_worker, None
        paths = (getattr(self, "_replay_input", None), getattr(self, "_replay_result", None))
        self._replay_input = self._replay_result = None
        try:
            if process is not None:
                await process.stop()
        finally:
            # A new generation may start while the old process is stopping.
            # Never unlink the new generation's request/result files.
            for path in paths:
                if path:
                    path.unlink(missing_ok=True)

    async def _monitor_replay(self, generation, process):
        try:
            code = await process.wait()
            if generation == self._replay_generation and self._busy == "replay":
                # Reap descendants and request/result files on natural exit too.
                await self._stop_replay_process()
                if generation != self._replay_generation:
                    return
                self._busy = None
                self._state["replay"] = {"status": "stopped" if code == 0 else "error", "url": None, "name": None}
                self.emit("state", None)
        except asyncio.CancelledError:
            return

    async def replay_start(self, name):
        name = _session(name)
        async with self._lock:
            if self._busy:
                raise RuntimeError("数据正在操作")
            rows = self._mock_local_rows if self.mock else self._state["local"]["rows"]
            if not any(row["name"] == name and row.get("status") == "saved" for row in rows):
                raise ValueError("本机不存在可回放的已完成录制")
            self._replay_generation += 1
            generation = self._replay_generation
            self._busy = "replay"
            self._state["replay"] = {"status": "starting", "url": None, "name": name}
            self.emit("state", None)
            try:
                if self.mock:
                    sock = socket.socket()
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                    sock.close()
                    process = await self.jobs.spawn([sys.executable, str(WEBUI_DIR / "dev/mock_data_worker.py"), str(port)],
                        cwd=str(WEBUI_DIR), log_name="data-mock-viewer")
                    self._replay_worker = process
                    url = f"http://127.0.0.1:{port}"
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and process.proc.poll() is None:
                        if generation != self._replay_generation:
                            raise asyncio.CancelledError
                        if await asyncio.to_thread(_viewer_ready_local, url):
                            break
                        await asyncio.sleep(.05)
                    else:
                        raise RuntimeError("Mock viewer did not start")
                    result = {"url": url}
                else:
                    _, result_path, process = await self._start_replay_process({"op": "replay", "name": name})
                    deadline = time.monotonic() + 60
                    result = None
                    while time.monotonic() < deadline:
                        if generation != self._replay_generation:
                            raise asyncio.CancelledError
                        if result_path.is_file() and not result_path.is_symlink():
                            result = json.loads(result_path.read_text(encoding="utf-8"))
                            if result.get("error"):
                                raise ReplayError(result["error"], process.log_path)
                            break
                        if process.proc.poll() is not None:
                            # An atomic result may have landed between the first
                            # file check and poll; inspect it on the next iteration.
                            if result_path.is_file() and not result_path.is_symlink():
                                continue
                            raise ReplayError("worker_exited", process.log_path)
                        await asyncio.sleep(.1)
                    if not result:
                        raise ReplayError("viewer_timeout", process.log_path)
                if generation != self._replay_generation:
                    raise asyncio.CancelledError
                self._state["replay"] = {"status": "ready", "url": result["url"], "name": name}
                self._replay_monitor = asyncio.create_task(self._monitor_replay(generation, process))
                self.emit("state", None)
                return dict(self._state["replay"])
            except BaseException:
                await self._stop_replay_process()
                if generation == self._replay_generation:
                    self._busy = None
                    self._state["replay"] = {"status": "stopped", "url": None, "name": None}
                    self.emit("state", None)
                raise

    async def replay_stop(self):
        if self._busy and self._busy != "replay":
            raise RuntimeError("其他数据任务正在运行，不能用停止回放解除其占用")
        self._replay_generation += 1
        monitor, self._replay_monitor = self._replay_monitor, None
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        await self._stop_replay_process()
        self._state["replay"] = {"status": "stopped", "url": None, "name": None}
        self._busy = None
        self.emit("state", None)
        return {"stopped": True, "mock": self.mock}

    async def shutdown(self):
        self._token_plans.clear()
        if self._replay_monitor:
            self._replay_monitor.cancel()
            await asyncio.gather(self._replay_monitor, return_exceptions=True)
            self._replay_monitor = None
        if self._replay_worker:
            try:
                await self._replay_worker.stop()
            except Exception:
                pass
            self._replay_worker = None
        if self._mock_viewer:
            self._mock_viewer.terminate()
            try:
                self._mock_viewer.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._mock_viewer.kill()
            self._mock_viewer = None
        for path in (getattr(self, "_replay_input", None), getattr(self, "_replay_result", None)):
            if path:
                path.unlink(missing_ok=True)
        self.emit("state", None)
