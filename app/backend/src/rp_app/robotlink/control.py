"""Guarded robot motor and inference controls over SSH -> remote rclpy std_srvs/Trigger.

Design adapted from origin/dev/webui's validated robot control contract:
- Fixed whitelisted Trigger services only (no arbitrary shell execution).
- Normal actions (enable, reset, start_inference) serialize in one lock; stop/disable
  use separate channels and increment control_epoch so pending enable sub-steps skip.
- Never retries on timeout or unparseable output: reports status="unknown".
- Service success is strictly a receipt ("已受理"), never real-time robot state.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Callable

from ..config import RobotConfig


@dataclass(frozen=True)
class RobotControlAction:
    id: str
    label: str
    group: str  # "normal" | "stop" | "disable"
    services: tuple[str, ...]
    confirm_title: str
    confirm_text: str
    confirm_label: str
    requires_confirm: bool = True


CONTROL_ACTIONS: tuple[RobotControlAction, ...] = (
    RobotControlAction(
        id="enable",
        label="使能并回零双手",
        group="normal",
        services=("/init_motors", "/dexhand_left/reset", "/dexhand_right/reset"),
        confirm_title="使能并回零双手",
        confirm_text="将依次调用板端使能与左右手回零服务. 请确认机器人已可靠支撑, 周围无人且急停有人看守. 服务返回成功仅代表已受理, 请现场观察双手回零完成.",
        confirm_label="确认使能",
    ),
    RobotControlAction(
        id="reset",
        label="复位关节",
        group="normal",
        services=("/reset_joints",),
        confirm_title="复位关节",
        confirm_text="将调用板端关节复位服务 (不是遥操的复原). 请确认机器人已支撑且周围无人, 现场观察复位完成.",
        confirm_label="确认复位",
    ),
    RobotControlAction(
        id="start_inference",
        label="开始推理",
        group="normal",
        services=("/start_inference",),
        confirm_title="开始推理",
        confirm_text="将调用板端开始推理服务. 请确认双手回零与关节复位已现场观察完成, 周围无人.",
        confirm_label="确认开始推理",
    ),
    RobotControlAction(
        id="stop_inference",
        label="停止推理",
        group="stop",
        services=("/stop_inference",),
        confirm_title="停止推理",
        confirm_text="将停止板端策略推理 (不等于失能, 不等于急停).",
        confirm_label="确认停止推理",
        requires_confirm=False,
    ),
    RobotControlAction(
        id="disable",
        label="电机失能",
        group="disable",
        services=("/deinit_motors",),
        confirm_title="电机失能",
        confirm_text="失能会使电机卸力, 机器人可能失去支撑力. 请先确认吊架或人工已稳固支撑机器人. 软件按钮不等于急停.",
        confirm_label="确认失能",
    ),
)
CONTROL_BY_ID: dict[str, RobotControlAction] = {a.id: a for a in CONTROL_ACTIONS}
NORMAL_GROUP = "normal"

ACCEPTED_SERVICES = frozenset({"/dexhand_left/reset", "/dexhand_right/reset"})
ACCEPTED_NOTE = "已受理, 不代表回零已完成"
CONTROL_TIMEOUT_S = 30.0
ROBOT_RMW = "rmw_fastrtps_cpp"

SERVICE_LABELS = {
    "/init_motors": "电机使能",
    "/dexhand_left/reset": "左手回零",
    "/dexhand_right/reset": "右手回零",
    "/reset_joints": "复位关节",
    "/start_inference": "开始推理",
    "/stop_inference": "停止推理",
    "/deinit_motors": "电机失能",
}

SUCCESS_MESSAGES = {
    "enable": "使能服务已受理, 已发送双手回零; 服务返回成功不代表动作已完成, 请现场观察",
    "reset": "复位服务已受理; 不代表动作已完成, 请现场观察",
    "start_inference": "开始推理服务已受理; 请现场核对站姿与推理状态后勾选确认",
    "stop_inference": "停止推理服务已受理 (仅停策略, 未失能)",
    "disable": "电机失能服务已受理",
}

# Bounded remote rclpy std_srvs/Trigger client executed on robot via SSH.
# Prints one marker-tagged JSON line and never auto-retries.
REMOTE_TRIGGER_CLIENT = r'''
import json
import sys
import time

SERVICE = sys.argv[1]
RESULT = {"rp_app_control": 1, "service": SERVICE, "sent": False}


def finish(**updates):
    RESULT.update(updates)
    print(json.dumps(RESULT, ensure_ascii=False))
    sys.exit(0)


try:
    import rclpy
    from std_srvs.srv import Trigger
except Exception as exc:
    finish(ok=False, error="setup",
           message="机器人无法加载 ROS/rclpy: %s: %s" % (type(exc).__name__, exc))

node = None
try:
    rclpy.init(args=None)
    node = rclpy.create_node("rp_app_control")
    client = node.create_client(Trigger, SERVICE)
    if not client.wait_for_service(timeout_sec=8.0):
        finish(ok=False, error="service-unavailable",
               message="服务 %s 在 8 秒内不可用 (板端程序未运行或 DDS 未连通)" % SERVICE)
    RESULT["sent"] = True
    future = client.call_async(Trigger.Request())
    deadline = time.monotonic() + 8.0
    while not future.done() and time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=0.1)
    if not future.done():
        finish(ok=False, error="call-timeout",
               message="服务 %s 已发送但 8 秒内无返回, 结果未知; 不要自动重试" % SERVICE)
    response = future.result()
    finish(ok=True, success=bool(response.success), message=str(response.message or ""))
except KeyboardInterrupt:
    finish(ok=False, error="interrupted", message="调用 %s 被中断" % SERVICE)
except Exception as exc:
    finish(ok=False, error="call-error",
           message="调用 %s 出错: %s: %s; 若请求已发出, 结果未知" % (SERVICE, type(exc).__name__, exc))
finally:
    try:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    except Exception:
        pass
'''

_PRECONNECT_RE = re.compile(
    r"Connection refused|Could not resolve hostname|No route to host|"
    r"Network is unreachable|Permission denied|Host key verification failed|"
    r"REMOTE HOST IDENTIFICATION HAS CHANGED|No \S+ host key is known|"
    r"Connection timed out"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_host(host: str) -> str:
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", host):
        raise ValueError("机器人主机名配置不合法")
    return host


def validate_user(user: str) -> str:
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}", user):
        raise ValueError("SSH 用户名配置不合法")
    return user


def validate_remote_path(path: str) -> str:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise ValueError("机器人部署路径必须是绝对路径")
    if ".." in Path(path).parts or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,240}", path):
        raise ValueError("机器人部署路径配置不合法")
    return path.rstrip("/") or "/"


def parse_trigger_reply(stdout: str, expected_service: str | None = None) -> dict[str, Any] | None:
    """Extract and validate the marker-tagged JSON result from remote stdout."""
    for line in reversed((stdout or "").splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            if "rp_app_control" in text:
                return None
            continue
        if not isinstance(value, dict) or value.get("rp_app_control") != 1:
            continue
        if expected_service is not None and value.get("service") != expected_service:
            return None
        if not isinstance(value.get("ok"), bool):
            return None
        if value["ok"] is True and not isinstance(value.get("success"), bool):
            return None
        if value["ok"] is False and not isinstance(value.get("error"), str):
            return None
        return value
    return None


@dataclass
class RobotControlStep:
    service: str
    label: str
    status: str  # succeeded | accepted | failed | unknown | skipped
    message: str


@dataclass
class RobotControlOutcome:
    action: str
    label: str
    status: str  # succeeded | failed | unknown
    message: str
    updated_at: str
    steps: list[RobotControlStep] = field(default_factory=list)


class RobotTriggerClient:
    """Executes whitelisted robot Trigger actions with stop/disable preemption safety."""

    def __init__(
        self,
        robot: RobotConfig,
        *,
        runner: Callable[[list[str], float], tuple[int, str]] | None = None,
    ) -> None:
        self.robot = robot
        self._runner = runner
        self._normal_lock = asyncio.Lock()
        self._stop_lock = asyncio.Lock()
        self._disable_lock = asyncio.Lock()
        self._epoch = 0

    def _lock_for(self, group: str) -> asyncio.Lock:
        if group == "stop":
            return self._stop_lock
        if group == "disable":
            return self._disable_lock
        return self._normal_lock

    def _build_ssh_argv(self, service: str) -> list[str]:
        user = validate_user(self.robot.user)
        host = validate_host(self.robot.host)
        port = int(self.robot.port)
        if not 1 <= port <= 65535:
            raise ValueError("SSH 端口配置不合法")
        deploy = validate_remote_path(self.robot.deploy_dir)
        ros_setup = validate_remote_path(self.robot.ros_setup)
        domain = str(self.robot.domain_id)
        if not re.fullmatch(r"\d{1,3}", domain) or not 0 <= int(domain) <= 232:
            raise ValueError("ROS_DOMAIN_ID 配置不合法")
        rmw = str(self.robot.rmw_implementation or ROBOT_RMW)
        if rmw != ROBOT_RMW:
            raise ValueError("机器人端仅验证过 Fast DDS (rmw_fastrtps_cpp)")
        prof_cfg = str(self.robot.control_dds_profile or "assets/rt_fastdds_profile.xml")
        if prof_cfg.startswith("/"):
            profile = validate_remote_path(prof_cfg)
        else:
            rel = prof_cfg.removeprefix("./")
            if ".." in Path(rel).parts or not re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", rel):
                raise ValueError("机器人控制 DDS 配置路径不合法")
            profile = f"{deploy}/{rel}"

        remote_cmd = (
            f"cd {shlex.quote(deploy)} && source {shlex.quote(ros_setup)} && "
            f"export ROS_DOMAIN_ID={domain} ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION={rmw} "
            f"FASTRTPS_DEFAULT_PROFILES_FILE={shlex.quote(profile)} && "
            f"exec python3 -c {shlex.quote(REMOTE_TRIGGER_CLIENT)} {shlex.quote(service)}"
        )
        return [
            "ssh",
            "-p",
            str(port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ConnectTimeout=8",
            "--",
            f"{user}@{host}",
            "bash -lc " + shlex.quote(remote_cmd),
        ]

    async def _exec_ssh(self, argv: list[str], timeout_s: float) -> tuple[int, str]:
        if self._runner is not None:
            return await asyncio.to_thread(self._runner, argv, timeout_s)

        def _run() -> tuple[int, str]:
            proc = subprocess.run(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            return proc.returncode, proc.stdout or ""

        return await asyncio.to_thread(_run)

    async def _invoke_service(self, service: str) -> RobotControlStep:
        label = SERVICE_LABELS.get(service, service)
        argv = self._build_ssh_argv(service)
        try:
            rc, stdout = await self._exec_ssh(argv, CONTROL_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return RobotControlStep(
                service=service,
                label=label,
                status="unknown",
                message=f"{label}调用超时, 是否已执行未知; 不要自动重试",
            )
        except OSError as exc:
            return RobotControlStep(
                service=service,
                label=label,
                status="failed",
                message=f"无法发起 SSH 调用: {exc}",
            )

        reply = parse_trigger_reply(stdout, expected_service=service)
        if reply is not None:
            msg = str(reply.get("message") or "")
            if reply.get("ok") is True:
                if reply.get("success") is True:
                    if service in ACCEPTED_SERVICES:
                        detail = f"{msg}; {ACCEPTED_NOTE}" if msg else ACCEPTED_NOTE
                        return RobotControlStep(service=service, label=label, status="accepted", message=detail)
                    return RobotControlStep(service=service, label=label, status="succeeded", message=msg or "服务返回成功")
                return RobotControlStep(service=service, label=label, status="failed", message=msg or "服务拒绝执行 (success=false)")
            err_kind = str(reply.get("error") or "")
            if err_kind in ("service-unavailable", "setup"):
                return RobotControlStep(service=service, label=label, status="failed", message=msg or "服务不可用")
            return RobotControlStep(service=service, label=label, status="unknown", message=msg or "结果未知")

        if rc in (126, 127):
            return RobotControlStep(service=service, label=label, status="failed", message=f"板端无法执行控制客户端 (rc={rc})")
        if rc == 255 and _PRECONNECT_RE.search(stdout or ""):
            last_line = next((ln.strip() for ln in reversed((stdout or "").splitlines()) if ln.strip()), f"rc={rc}")
            return RobotControlStep(service=service, label=label, status="failed", message=f"SSH 未连上板端: {last_line}")
        return RobotControlStep(
            service=service,
            label=label,
            status="unknown",
            message=f"{label}未返回可解析结果, SSH 可能中断; 不要自动重试",
        )

    async def execute(self, action_id: str) -> RobotControlOutcome:
        spec = CONTROL_BY_ID.get(action_id)
        if spec is None:
            raise ValueError(f"未知板端控制动作: {action_id}")

        if spec.group != NORMAL_GROUP:
            # Preempt any in-flight normal multi-step sequence before its next sub-step.
            self._epoch += 1

        lock = self._lock_for(spec.group)
        async with lock:
            token = self._epoch
            steps: list[RobotControlStep] = []
            safety_cancelled = False

            for idx, service in enumerate(spec.services):
                label = SERVICE_LABELS.get(service, service)
                if idx > 0 and spec.group == NORMAL_GROUP and token != self._epoch:
                    safety_cancelled = True
                    steps.append(
                        RobotControlStep(
                            service=service,
                            label=label,
                            status="skipped",
                            message="未发送: 收到停止推理或失能请求; 已发送的操作无法撤回",
                        )
                    )
                    continue
                if spec.id == "enable" and idx > 0 and steps[0].status != "succeeded":
                    reason = "使能未成功" if steps[0].status == "failed" else "使能结果未知"
                    steps.append(
                        RobotControlStep(
                            service=service,
                            label=label,
                            status="skipped",
                            message=f"未发送: {reason}",
                        )
                    )
                    continue
                steps.append(await self._invoke_service(service))

            statuses = [s.status for s in steps if s.status != "skipped"]
            has_skipped = any(s.status == "skipped" for s in steps)
            if "unknown" in statuses:
                status = "unknown"
            elif "failed" in statuses or has_skipped:
                status = "failed"
            else:
                status = "succeeded"

            if status == "succeeded":
                message = SUCCESS_MESSAGES[spec.id]
            else:
                problems = [f"{s.label}: {s.message}" for s in steps if s.status in ("failed", "unknown")]
                message = f"{spec.label}未完成"
                if problems:
                    message += ". " + "; ".join(problems)
                if safety_cancelled:
                    message += ". 收到停止推理或失能请求, 后续步骤未发送"
                if status == "unknown":
                    message = "结果待确认. " + message

            return RobotControlOutcome(
                action=spec.id,
                label=spec.label,
                status=status,
                message=message,
                updated_at=_utc_now(),
                steps=steps,
            )
