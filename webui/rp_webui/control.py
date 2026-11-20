"""Robot motor and inference controls for the web console.

The robot's ``inference_node`` and dexhand driver already expose plain
``std_srvs/Trigger`` services.  Nothing here changes the robot side: this module
only builds a small, bounded rclpy client that a strict SSH call runs remotely,
and defines which service each page action may invoke.

Responses are JSON with a marker so unrelated remote output cannot be mistaken
for a service result.  Business success always comes from the Trigger response,
never from an exit code.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from .jobs import CommandTimeout


@dataclass(frozen=True)
class ControlAction:
    id: str
    label: str
    group: str
    services: tuple[str, ...]


# Normal actions share one group so enabling, inference and resets cannot
# interleave.  stop/disable get their own groups: they must remain available
# while a normal action or a download is running.
CONTROL_ACTIONS = (
    ControlAction("enable", "使能电机", "robot-control",
                  ("/init_motors", "/dexhand_left/reset", "/dexhand_right/reset")),
    ControlAction("reset", "复位关节", "robot-control", ("/reset_joints",)),
    ControlAction("start_inference", "开始推理", "robot-control", ("/start_inference",)),
    ControlAction("reset_left", "左手回零", "robot-control", ("/dexhand_left/reset",)),
    ControlAction("reset_right", "右手回零", "robot-control", ("/dexhand_right/reset",)),
    ControlAction("wave_left", "左手测试", "robot-control", ("wave_left",)),
    ControlAction("wave_right", "右手测试", "robot-control", ("wave_right",)),
    ControlAction("stop_inference", "停止推理", "robot-stop", ("/stop_inference",)),
    ControlAction("disable", "失能电机", "robot-disable", ("/deinit_motors",)),
)
CONTROL_BY_ID = {action.id: action for action in CONTROL_ACTIONS}
NORMAL_GROUP = "robot-control"
# Wave is the board handle's direction-key hand test: a 10 s publisher on
# /dexhand_<side>/cmd (thumb sweep, thumb sweep, four-finger wave).  It is not a
# Trigger, so the remote run prints begin/end markers and its own exit code.
WAVE_ACTIONS = {"wave_left": "left", "wave_right": "right"}
WAVE_SCRIPT = "rphand_ros wave.py"
WAVE_SECONDS = 10
WAVE_TIMEOUT_S = 30
WAVE_BEGIN = "__RP_WEBUI_WAVE_BEGIN__"
WAVE_END = "__RP_WEBUI_WAVE_END__"
# A hand reset Trigger only accepts the request; it does not report completion.
ACCEPTED_SERVICES = frozenset({"/dexhand_left/reset", "/dexhand_right/reset"})
ACCEPTED_NOTE = "已受理，不代表回零已完成"
# The robot's ROS setup and DDS profile are already deployed with the programs;
# this client must use the same Fast DDS profile and domain as the startup script.
PROFILE_RELATIVE = "assets/rt_fastdds_profile.xml"
CONTROL_TIMEOUT_S = 30

# Run with: python3 -c <this text> <service-name>
# Exactly one marker-tagged JSON object is printed.  No eval, no retry; a
# timeout or error after the request was written is reported as uncertain.
REMOTE_CLIENT = r'''
import json
import sys
import time

SERVICE = sys.argv[1]
RESULT = {"rp_webui_control": 1, "service": SERVICE, "sent": False}


def finish(**updates):
    RESULT.update(updates)
    print(json.dumps(RESULT, ensure_ascii=False))
    sys.exit(0)


try:
    import rclpy
    from std_srvs.srv import Trigger
except Exception as exc:
    finish(ok=False, error="setup",
           message="机器人无法加载 ROS/rclpy：%s: %s" % (type(exc).__name__, exc))

node = None
try:
    rclpy.init(args=None)
    node = rclpy.create_node("rp_webui_control")
    client = node.create_client(Trigger, SERVICE)
    if not client.wait_for_service(timeout_sec=8.0):
        finish(ok=False, error="service-unavailable",
               message="服务 %s 在 8 秒内不可用（机器人程序未运行或 DDS 未连通）" % SERVICE)
    RESULT["sent"] = True
    future = client.call_async(Trigger.Request())
    deadline = time.monotonic() + 8.0
    while not future.done() and time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=0.1)
    if not future.done():
        finish(ok=False, error="call-timeout",
               message="服务 %s 已发送但没有在 8 秒内返回，结果未知；不要自动重试" % SERVICE)
    response = future.result()
    finish(ok=True, success=bool(response.success), message=str(response.message or ""))
except KeyboardInterrupt:
    finish(ok=False, error="interrupted", message="调用 %s 被中断" % SERVICE)
except Exception as exc:
    finish(ok=False, error="call-error",
           message="调用 %s 出错：%s: %s；若请求已发出，结果未知" % (
               SERVICE, type(exc).__name__, exc))
finally:
    try:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    except Exception:
        pass
'''


class ControlUnknown(CommandTimeout):
    """Outcome not confirmed.  JobManager maps this to the ``unknown`` status."""

    def __init__(self, message, log_path=None):
        self.log_path = str(log_path) if log_path else ""
        RuntimeError.__init__(self, message)


def service_label(service):
    """Readable prefix for a step message; the raw service name stays in ``service``."""
    return {
        "/init_motors": "使能",
        "/reset_joints": "复位关节",
        "/start_inference": "开始推理",
        "/stop_inference": "停止推理",
        "/deinit_motors": "失能",
        "/dexhand_left/reset": "左手回零",
        "/dexhand_right/reset": "右手回零",
        "wave_left": "左手测试",
        "wave_right": "右手测试",
    }.get(service, service)


SUCCESS_MESSAGES = {
    "enable": "使能服务已受理，已发送双手回零；服务返回成功不代表动作已完成",
    "reset": "复位服务已受理；不代表动作已完成",
    "start_inference": "开始推理服务已受理",
    "stop_inference": "停止推理服务已受理",
    "disable": "失能服务已受理",
    "reset_left": "左手回零服务已受理；不代表动作已完成",
    "reset_right": "右手回零服务已受理；不代表动作已完成",
    "wave_left": "左手测试动作已发送（约 10 秒）；返回成功不代表动作正常，请现场观察",
    "wave_right": "右手测试动作已发送（约 10 秒）；返回成功不代表动作正常，请现场观察",
}


def parse_reply(stdout, service=None):
    """Return the last valid marker-tagged JSON object, or None.

    Scans from the end so a ROS setup warning printed before the client result
    cannot hide it.  Deliberately does not ``eval``.  A reply that names another
    service, or whose ``ok``/``success``/``error`` fields have the wrong shape,
    is rejected so the caller reports an unknown outcome rather than inventing
    a definite rejection.
    """
    for line in reversed((stdout or "").splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            if "rp_webui_control" in text:
                return None
            continue
        if not isinstance(value, dict) or value.get("rp_webui_control") != 1:
            continue
        if service is not None and value.get("service") != service:
            return None
        if not isinstance(value.get("ok"), bool):
            return None
        if value["ok"] is True and not isinstance(value.get("success"), bool):
            return None
        if value["ok"] is False and not isinstance(value.get("error"), str):
            return None
        return value
    return None
