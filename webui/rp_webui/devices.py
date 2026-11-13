"""Device checks and guarded robot-side controls for the web console.

All external commands go through the shared jobs.run_command adapter. Mock mode
never invokes it. SSH commands are fixed, batch-mode operations with strict host
key checking; values from configuration are validated before being interpolated.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET

from . import modes
from .environment import basic_environment

WEBUI_DIR = Path(__file__).resolve().parents[1]
CONFIG_PATH = WEBUI_DIR / "config" / "devices.json"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_config():
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        transfer_path = modes.TELEOP_DIR / "configs" / "recording_transfer.json"
        transfer = json.loads(transfer_path.read_text(encoding="utf-8"))
        pn_path = modes.TELEOP_DIR / "configs" / "teleop" / "pnlink.yaml"
        import yaml
        pn_config = yaml.safe_load(pn_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"设备配置不可用：{exc}") from exc
    if not isinstance(raw, dict) or not isinstance(transfer, dict) or not isinstance(pn_config, dict):
        raise ValueError("设备配置格式无效")
    pn = pn_config.get("pn", {})
    raw["pnlink"] = {"host": pn.get("server_ip"), "port": pn.get("server_port"),
                     "local_ip": pn.get("network", {}).get("local_ip")}
    host = transfer.get("host", "")
    if not isinstance(host, str) or "@" not in host:
        raise ValueError("recording_transfer.json 的 host 必须包含 user@host")
    user, address = host.split("@", 1)
    raw["robot"].update({"user": user, "host": address, "port": transfer.get("port", 22),
                         "recording_root": transfer.get("remote_root")})
    return raw


def _valid_host(host):
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", host):
        raise ValueError("设备主机名配置不合法")
    return host


def _valid_user(user):
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}", user):
        raise ValueError("SSH 用户配置不合法")
    return user


def _valid_remote_path(path):
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise ValueError("机器人部署路径必须是绝对路径")
    parts = Path(path).parts
    if ".." in parts or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,240}", path):
        raise ValueError("机器人部署路径配置不合法")
    return path.rstrip("/") or "/"


class DeviceService:
    def __init__(self, jobs, emit, *, mock=False):
        self.jobs = jobs
        self.emit = emit
        self.mock = bool(mock)
        self.config = _read_config()
        self._checks = {}
        self._snapshot_updated_at = _now()
        self._route_checked_monotonic = None
        self._results = {"check": None, "robot_start": None, "robot_stop": None,
                         "recovery_preview": None, "recovery_stop": None}
        self._recovery_tokens = {}
        self._mock_recording = {"session_id": "mock-session-1", "state": "recording"}
        self._started_by_service = False
        self._robot = {"status": "unknown", "message": "尚未检查", "updated_at": None,
                       "sessions": {}, "disk": None, "capture_preserved_on_stop": True}
        self._capabilities = {
            "check": True, "robot_start": True, "robot_stop": True,
            "pc_service": {"status": "unsupported", "start": False},
            "recovery_stop": {"status": "disabled", "enabled": False},
            "mock": self.mock,
        }

    def snapshot(self):
        return {
            "mock": self.mock,
            "updated_at": self._snapshot_updated_at,
            "mode": self._last_mode if hasattr(self, "_last_mode") else None,
            "checks": {name: dict(value) for name, value in self._checks.items()},
            "results": json.loads(json.dumps(self._results)),
            "capabilities": json.loads(json.dumps(self._capabilities)),
            "robot": json.loads(json.dumps(self._robot)),
            "prepare": {"status": "available", "source": "fresh route or explicit environment",
                        "message": "启动前准备 DDS runtime 副本"},
            "pc_service": {"status": "unknown", "supported": False,
                           "message": "尚无可靠健康检测与重复启动判据"},
        }

    def _emit(self):
        self._snapshot_updated_at = _now()
        try:
            self.emit("state", None)
        except TypeError:
            self.emit()

    @staticmethod
    def _explicit_dds_ip(path):
        try:
            tree = ET.parse(path)
            addresses = [el for el in tree.iter() if el.tag.rsplit("}", 1)[-1] == "address"]
            if len(addresses) != 1:
                raise ValueError("显式 DDS 文件的网卡地址不唯一")
            return str(ipaddress.IPv4Address((addresses[0].text or "").strip()))
        except (OSError, ET.ParseError, ipaddress.AddressValueError) as exc:
            raise ValueError(f"显式 DDS 文件无效：{exc}") from exc

    @staticmethod
    def _tcp_check(host, port):
        with socket.create_connection((host, port), timeout=3):
            return True

    async def _command(self, argv, *, timeout=30, log_name="device"):
        """Use the shared jobs runner in a worker thread, never execute a shell."""
        return await self.jobs.run_command(argv, timeout=timeout, cwd=None, env=None,
                                            log_name=log_name)

    @staticmethod
    def _result(result):
        return {"returncode": result.returncode, "stdout": result.stdout or "",
                "log_path": str(result.log_path) if result.log_path else None}

    @staticmethod
    def _ssh_target(robot):
        return f"{_valid_user(robot['user'])}@{_valid_host(robot['host'])}"

    def _ssh_argv(self, remote_command):
        robot = self.config["robot"]
        port = robot.get("port", 22)
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("SSH 端口配置不合法")
        return ["ssh", "-p", str(port), "-o", "BatchMode=yes", "-o",
                "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8", "--",
                self._ssh_target(robot), remote_command]

    async def _ssh_check(self):
        robot = self.config["robot"]
        deploy = _valid_remote_path(robot["deploy_dir"])
        sessions = robot.get("sessions", [])
        recording_root = _valid_remote_path(robot["recording_root"])
        if not isinstance(sessions, list) or not sessions or any(
                not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", s) for s in sessions):
            raise ValueError("screen 会话配置不合法")
        # Preserve strict errors. screen's documented empty result is the only
        # successful no-session case; missing screen or other errors stay unknown.
        script = (f"cd {shlex.quote(deploy)} && "
                  "printf '%s\\n' '__WEBUI_DISK__' && "
                  f"df -Pk {shlex.quote(recording_root)} && "
                  "printf '%s\\n' '__WEBUI_SCREEN__' && "
                  "if ! command -v screen >/dev/null 2>&1; then exit 127; fi; "
                  "screen_out=$(screen -ls 2>&1); rc=$?; "
                  'printf \'%s\\n\' "$screen_out"; '
                  'if [ $rc -eq 1 ] && printf \'%s\' "$screen_out" | grep -q \'No Sockets found\'; '
                  "then exit 0; else exit $rc; fi")
        result = await self._command(self._ssh_argv(script), timeout=30, log_name="device-check")
        text = result.stdout or ""
        parsed = {"ssh": "ok" if result.returncode == 0 else "failed", "sessions": {},
                  "disk": None, "sessions_known": result.returncode == 0,
                  "returncode": result.returncode,
                  "log_path": str(result.log_path) if result.log_path else None}
        screen_text = text.split("__WEBUI_SCREEN__", 1)[-1] if "__WEBUI_SCREEN__" in text else ""
        for session in sessions:
            parsed["sessions"][session] = bool(re.search(rf"\b{re.escape(session)}\b", screen_text))
        disk_text = text.split("__WEBUI_DISK__", 1)[-1].split("__WEBUI_SCREEN__", 1)[0]
        for line in disk_text.splitlines():
            fields = line.split()
            if len(fields) >= 6 and fields[0].startswith("/"):
                parsed["disk"] = {"filesystem": fields[0], "size_kb": fields[1],
                                  "used_kb": fields[2], "available_kb": fields[3],
                                  "use_percent": fields[4], "mount": fields[5]}
                break
        if result.returncode:
            parsed["ssh"] = "failed"
        return parsed

    async def check(self, mode="pnlink"):
        if mode not in {m.id for m in modes.MODES}:
            raise ValueError("未知设备检查模式")
        checked_at = _now()
        if self.mock:
            pn = {"status": "ok", "host": self.config["pnlink"]["host"],
                  "message": "模拟检查通过（不代表真实设备连通）", "checked_at": checked_at}
            old_sessions = self._robot.get("sessions", {})
            robot = {"ssh": "ok", "sessions": {s: old_sessions.get(s, False)
                                                    for s in self.config["robot"]["sessions"]},
                     "sessions_known": True,
                     "disk": {"available_kb": "10485760", "use_percent": "25%"},
                     "returncode": 0, "log_path": None}
        else:
            if mode == "pnlink":
                pn_cfg = self.config["pnlink"]
                host = _valid_host(pn_cfg["host"])
                port = pn_cfg.get("port", 8080)
                if not isinstance(port, int) or not 1 <= port <= 65535:
                    raise ValueError("PN-Link 端口配置不合法")
                try:
                    await asyncio.to_thread(self._tcp_check, host, port)
                    reachable = True
                except OSError:
                    reachable = False
                pn = {"status": "ok" if reachable else "failed", "host": host,
                      "message": "TCP 可连接；不代表数据流已就绪" if reachable else "PN-Link TCP 连接失败",
                      "checked_at": checked_at}
            else:
                pn = {"status": "not_applicable", "checked_at": checked_at,
                      "message": "此模式不使用 PN-Link"}
            # All real ROS modes require a fresh route for isolated DDS config.
            route = {"status": "unknown", "source_ip": None, "checked_at": checked_at}
            self._route_checked_monotonic = None
            if not modes.MODES_BY_ID[mode].demo:
                try:
                    route_result = await self._command(
                        ["ip", "-4", "route", "get", self.config["robot"]["host"]],
                        timeout=10, log_name="device-route")
                    match = re.search(r"(?:^|\s)src\s+(\d{1,3}(?:\.\d{1,3}){3})(?:\s|$)",
                                      route_result.stdout or "")
                    if route_result.returncode == 0 and match:
                        route["source_ip"] = str(ipaddress.IPv4Address(match.group(1)))
                        route["status"] = "ok"
                        route["explicit_ip"] = None
                        route["checked_at"] = checked_at
                        self._route_checked_monotonic = time.monotonic()
                    else:
                        route["status"] = "failed"
                except Exception:
                    route["status"] = "failed"
            if not modes.MODES_BY_ID[mode].demo:
                explicit_path = os.environ.get("FASTRTPS_DEFAULT_PROFILES_FILE")
                if explicit_path:
                    explicit_file = Path(explicit_path).expanduser().resolve()
                    # Explicit engineer configuration is a read-only input, not an output.
                    if not explicit_file.is_file():
                        raise ValueError("显式 DDS 配置不存在")
                    route["explicit_path"] = str(explicit_file)
                    route["explicit_ip"] = self._explicit_dds_ip(route["explicit_path"])
                    if route.get("source_ip") and route["explicit_ip"] != route["source_ip"]:
                        raise ValueError("显式 DDS 网卡地址与新鲜路由源地址冲突")
            self._checks["runtime_route"] = route
            if modes.MODES_BY_ID[mode].demo:
                robot = {"ssh": "not_applicable", "sessions": {}, "disk": None,
                         "sessions_known": False, "returncode": None, "log_path": None}
            else:
                try:
                    robot = await self._ssh_check()
                except Exception as exc:
                    robot = {"ssh": "failed", "sessions": {}, "disk": None,
                             "sessions_known": False, "message": str(exc), "log_path": None}
        route_check = self._checks.get("runtime_route", {"status": "unknown", "source_ip": None,
                                                              "checked_at": checked_at})
        checks = {"runtime_route": route_check,
                  "pnlink": pn, "robot": {"status": robot["ssh"], "checked_at": checked_at,
                                               "sessions": robot["sessions"], "disk": robot["disk"],
                                               "log_path": robot.get("log_path")}}
        checks["ros"] = {**basic_environment(mode, mock=self.mock), "checked_at": checked_at}
        checks["pc_service"] = {"status": "unsupported", "checked_at": checked_at,
                                "message": "暂不支持自动检测或启动 PC Service"}
        self._checks = checks
        previous_running = self._robot.get("status") == "running"
        has_screen = any(robot["sessions"].values())
        self._robot = {"status": ("running" if previous_running or has_screen else
                                  "ready_to_start" if robot["ssh"] == "ok" and robot.get("sessions_known") else "unknown"),
                       "message": "SSH 可用；screen 会话仅作重复启动保护，不代表健康" if robot.get("sessions_known") else "SSH/screen 状态未知，禁止启停",
                       "updated_at": checked_at, "sessions": robot["sessions"],
                       "disk": robot["disk"], "capture_preserved_on_stop": True,
                       "ssh_log_path": robot.get("log_path")}
        self._capabilities["recovery_stop"] = {
            "status": "disabled", "enabled": False,
            "message": "等待现场验证状态新鲜度、服务接口和最终状态"}
        self._last_mode = mode
        response = {"mode": mode, "checked_at": checked_at, "checks": checks,
                    "robot": self._robot, "capabilities": self._capabilities}
        self._results["check"] = response
        self._emit()
        return response

    async def robot_start(self, ego=False):
        if not isinstance(ego, bool):
            raise ValueError("ego 必须是布尔值")
        if not self.mock and getattr(self, "_last_mode", None) == "pn_demo":
            raise RuntimeError("演示模式禁止真实机器人启停")
        if self._robot.get("updated_at") is None:
            raise RuntimeError("请先执行设备检查")
        if self.mock:
            if self._robot["status"] == "running" or any(self._robot["sessions"].values()):
                raise RuntimeError("已有机器人 screen 会话或模拟进程运行，拒绝重复启动")
            self._started_by_service = True
            self._robot.update(status="running", message="模拟启动已受理（未连接机器人）",
                               updated_at=_now())
            self._emit()
            response = {"status": "succeeded", "mock": True, "message": self._robot["message"]}
            self._results["robot_start"] = response
            return response
        fresh = await self._ssh_check()
        if fresh["ssh"] != "ok" or not fresh.get("sessions_known"):
            self._robot.update(status="unknown", message="启动前 SSH/screen 复核失败，状态未知",
                               updated_at=_now())
            raise RuntimeError("启动前无法确认机器人及 screen 状态")
        self._robot.update(sessions=fresh["sessions"], disk=fresh["disk"])
        if any(fresh["sessions"].values()):
            self._robot.update(status="running", message="启动前发现已有 screen 会话，拒绝重复启动",
                               updated_at=_now())
            raise RuntimeError("已有机器人 screen 会话，拒绝重复启动")
        robot = self.config["robot"]
        deploy = _valid_remote_path(robot["deploy_dir"])
        setup = _valid_remote_path(robot["ros_setup"])
        script = (f"cd {shlex.quote(deploy)} && source {shlex.quote(setup)} && "
                  "export ROS_DOMAIN_ID=0 ROS_LOCALHOST_ONLY=0 "
                  "RMW_IMPLEMENTATION=rmw_fastrtps_cpp && "
                  "./tools/start_rp1_teleop.sh --capture" + (" --ego" if ego else ""))
        try:
            result = await self._command(self._ssh_argv("bash -lc " + shlex.quote(script)),
                                         timeout=45, log_name="robot-start")
        except Exception as exc:
            # Do not retry remote side effects: timeout may mean it started remotely.
            from .jobs import CommandTimeout
            if isinstance(exc, CommandTimeout):
                self._robot.update(status="unknown", message="启动命令超时，远端结果未知；禁止自动重试",
                                   updated_at=_now())
                self._emit()
            raise
        ok = result.returncode == 0
        if not ok:
            self._robot.update(status="unknown", message="机器人启动脚本失败",
                               updated_at=_now(), start_log_path=str(result.log_path) if result.log_path else None)
            self._results["robot_start"] = {"status": "failed", "returncode": result.returncode,
                                             "log_path": str(result.log_path) if result.log_path else None}
            raise RuntimeError("机器人启动失败；请查看任务日志，不要自动重试")
        self._started_by_service = ok
        self._robot.update(status="running" if ok else "unknown",
                           message="启动脚本已返回；screen 不代表组件健康" if ok else "机器人启动失败",
                           updated_at=_now(), start_log_path=str(result.log_path) if result.log_path else None)
        self._emit()
        response = {"status": "succeeded" if ok else "failed", "mock": False,
                    "returncode": result.returncode, "log_path": str(result.log_path) if result.log_path else None,
                    "message": self._robot["message"]}
        self._results["robot_start"] = response
        return response

    async def robot_stop(self):
        if not self.mock and getattr(self, "_last_mode", None) == "pn_demo":
            raise RuntimeError("演示模式禁止真实机器人启停")
        if self.mock:
            self._started_by_service = False
            self._robot.update(status="stopped", message="模拟停止已受理；capture 会话保留",
                               updated_at=_now())
            self._emit()
            response = {"status": "succeeded", "mock": True, "capture_preserved": True}
            self._results["robot_stop"] = response
            return response
        if self._robot.get("updated_at") is None:
            raise RuntimeError("请先检查设备")
        fresh = await self._ssh_check()
        if fresh["ssh"] != "ok" or not fresh.get("sessions_known"):
            self._robot.update(status="unknown", message="停止前 SSH/screen 复核失败，状态未知",
                               updated_at=_now())
            raise RuntimeError("停止前无法确认机器人 screen 状态")
        active = any(fresh["sessions"].values())
        if not active:
            raise RuntimeError("新鲜检查未发现机器人 screen 会话")
        robot = self.config["robot"]
        deploy = _valid_remote_path(robot["deploy_dir"])
        script = f"cd {shlex.quote(deploy)} && ./tools/stop_rp1_teleop.sh"
        try:
            result = await self._command(self._ssh_argv("bash -lc " + shlex.quote(script)),
                                         timeout=45, log_name="robot-stop")
        except Exception as exc:
            from .jobs import CommandTimeout
            if isinstance(exc, CommandTimeout):
                self._robot.update(status="unknown", message="停止超时，远端结果未知；capture_session 保留",
                                   updated_at=_now())
                self._emit()
            raise
        ok = result.returncode == 0
        if not ok:
            self._robot.update(status="unknown", message="机器人停止脚本失败",
                               updated_at=_now(), stop_log_path=str(result.log_path) if result.log_path else None)
            self._results["robot_stop"] = {"status": "failed", "returncode": result.returncode,
                                            "log_path": str(result.log_path) if result.log_path else None}
            raise RuntimeError("机器人停止失败；capture_session 保留，请查看任务日志")
        self._started_by_service = False if ok else self._started_by_service
        self._robot.update(status="stopped" if ok else "unknown",
                           message="停止脚本完成；capture_session 仍保留" if ok else "停止脚本失败",
                           updated_at=_now())
        self._emit()
        response = {"status": "succeeded" if ok else "failed", "returncode": result.returncode,
                    "capture_preserved": True, "log_path": str(result.log_path) if result.log_path else None}
        self._results["robot_stop"] = response
        return response

    async def recovery_preview(self, client):
        # Real status source is not validated; never infer an actionable session.
        if self.mock:
            if self._mock_recording["state"] not in {"recording", "saving"}:
                raise RuntimeError("没有可恢复的模拟录制")
            token = uuid.uuid4().hex
            self._recovery_tokens[token] = {"client": client,
                                            "session_id": self._mock_recording["session_id"],
                                            "expires": asyncio.get_running_loop().time() + 120}
            response = {"status": "preview", "mock": True, "token": token,
                        "session_id": self._mock_recording["session_id"],
                        "recording_state": self._mock_recording["state"],
                        "message": "仅模拟预览，不会发出 ROS 命令",
                        "confirmation": "确认停止模拟遗留录制？"}
            self._results["recovery_preview"] = response
            return response
        self._capabilities["recovery_stop"] = {"status": "disabled", "enabled": False,
                                                "message": "现场验证前不提供真实遗留录制恢复"}
        raise RuntimeError("真实遗留录制恢复在完成现场验证前保持禁用")

    async def recovery_stop(self, client, token):
        if self.mock:
            row = self._recovery_tokens.pop(token, None)
            if not row or row["client"] != client or asyncio.get_running_loop().time() > row["expires"]:
                raise ValueError("恢复确认令牌无效、过期或已使用")
            if self._mock_recording["session_id"] != row["session_id"]:
                raise RuntimeError("模拟录制 session 已变化，拒绝停止新 session")
            if self._mock_recording["state"] not in {"recording", "saving"}:
                raise RuntimeError("模拟录制状态已变化，拒绝停止")
            self._mock_recording["state"] = "saved"
            response = {"status": "succeeded", "mock": True, "session_id": row["session_id"],
                        "message": "模拟恢复完成；未调用 ROS 服务"}
            self._results["recovery_stop"] = response
            return response
        raise RuntimeError("真实遗留录制恢复在完成现场验证前保持禁用")

    def prepare_environment(self, mode, inherited_env):
        """Build isolated runtime environment without blocking I/O or commands."""
        selected = modes.MODES_BY_ID.get(str(mode))
        if isinstance(mode, modes.Mode):
            selected = mode
        else:
            selected = modes.MODES_BY_ID.get(str(mode))
        if selected is None:
            raise ValueError("未知设备准备模式")
        if self.mock:
            return {}
        env = {}
        if selected.demo:
            env.update({"ROS_LOCALHOST_ONLY": "1", "ROS_DOMAIN_ID": "166"})
            env.update({k: v for k, v in selected.env.items() if v is not None})
            return env
        runtime = self._checks.get("runtime_route")
        explicit = (inherited_env or {}).get("FASTRTPS_DEFAULT_PROFILES_FILE")
        if not runtime or not runtime.get("source_ip") or self._route_checked_monotonic is None or \
                time.monotonic() - self._route_checked_monotonic > 120:
            raise ValueError("缺少新鲜机器人路由地址（有效期 120 秒）；请重新检查设备")
        source_ip = str(ipaddress.IPv4Address(runtime["source_ip"]))
        if explicit:
            explicit_file = Path(explicit).expanduser().resolve()
            # Engineer-supplied DDS files are read-only inputs, including the original SOP file.
            if not explicit_file.is_file():
                raise ValueError("显式 DDS 配置不存在")
            explicit_ip = self._explicit_dds_ip(explicit_file)
            if explicit_ip != source_ip:
                raise ValueError("显式 DDS 网卡地址与新鲜路由源地址冲突")
            env = {"ROS_DOMAIN_ID": str((inherited_env or {}).get("ROS_DOMAIN_ID") or
                                         self.config["runtime"]["domain_id"]),
                   "ROS_LOCALHOST_ONLY": str((inherited_env or {}).get("ROS_LOCALHOST_ONLY", "0")),
                   "RMW_IMPLEMENTATION": str((inherited_env or {}).get("RMW_IMPLEMENTATION") or
                                              self.config["runtime"]["rmw_implementation"]),
                   "FASTRTPS_DEFAULT_PROFILES_FILE": str(explicit_file)}
            capture = (inherited_env or {}).get("CAPTURE_SETUP") or self.config["runtime"].get("capture_setup")
            if capture:
                capture_path = Path(capture).expanduser().resolve()
                if not capture_path.is_file():
                    raise ValueError("配置的 CAPTURE_SETUP 不存在")
                env["CAPTURE_SETUP"] = str(capture_path)
            return env
        dds = self.config["dds"]
        template = (WEBUI_DIR / dds["template"]).resolve()
        configured_target = (WEBUI_DIR / dds["runtime"]).resolve()
        try:
            relative_target = configured_target.relative_to((WEBUI_DIR / "runtime").resolve())
        except ValueError as exc:
            raise ValueError("生成的 DDS 配置只能写入 webui/runtime") from exc
        target = (modes.RUNTIME_DIR / relative_target).resolve()
        if not target.is_relative_to(modes.RUNTIME_DIR.resolve()):
            raise ValueError("DDS 输出路径越界")
        if not template.is_file() or WEBUI_DIR not in template.parents:
            # The repository template is outside webui but must remain inside project root.
            repo = WEBUI_DIR.parent.resolve()
            if not template.is_file() or repo not in template.parents:
                raise ValueError("Fast DDS 模板路径无效")
        try:
            tree = ET.parse(template)
        except (OSError, ET.ParseError) as exc:
            raise ValueError(f"无法读取 Fast DDS 模板：{exc}") from exc
        addresses = [el for el in tree.iter() if el.tag.rsplit("}", 1)[-1] == "address"]
        if len(addresses) != 1:
            raise ValueError("Fast DDS 模板网卡地址不唯一，拒绝生成配置")
        try:
            current_ip = str(ipaddress.IPv4Address((addresses[0].text or "").strip()))
        except ipaddress.AddressValueError as exc:
            raise ValueError("模板 DDS 地址无效") from exc
        addresses[0].text = source_ip
        target.parent.mkdir(parents=True, exist_ok=True)
        tree.write(target, encoding="UTF-8", xml_declaration=True)
        env.update({"ROS_DOMAIN_ID": str((inherited_env or {}).get("ROS_DOMAIN_ID") or self.config["runtime"]["domain_id"]),
                    "ROS_LOCALHOST_ONLY": str((inherited_env or {}).get("ROS_LOCALHOST_ONLY", "0")),
                    "RMW_IMPLEMENTATION": str((inherited_env or {}).get("RMW_IMPLEMENTATION") or
                                               self.config["runtime"]["rmw_implementation"]),
                    "FASTRTPS_DEFAULT_PROFILES_FILE": str(target)})
        capture = (inherited_env or {}).get("CAPTURE_SETUP") or self.config["runtime"].get("capture_setup")
        if capture:
            capture_path = Path(capture).expanduser().resolve()
            if not capture_path.is_file():
                raise ValueError("配置的 CAPTURE_SETUP 不存在")
            env["CAPTURE_SETUP"] = str(capture_path)
        return env
