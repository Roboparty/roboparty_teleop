"""Read-only installation checks, not a ROS/SDK or robot health probe."""
import os
from pathlib import Path
import shutil
import sys

from . import modes


def basic_environment(mode, *, mock=False, environ=None, which=None,
                      platform=None, ros_setup=None, capture_setup=None):
    selected = modes.MODES_BY_ID[mode]
    if mock:
        return {"status": "unknown", "message": "模拟模式：不检测本机真实 ROS/SDK 环境", "items": []}
    platform = platform or sys.platform
    if platform != "linux":
        return {"status": "unsupported", "message": "真实环境检测仅支持 Linux；Windows 请使用模拟模式", "items": []}
    env = os.environ if environ is None else environ
    which = which or shutil.which
    items = []

    def add(key, label, present, required=True):
        items.append({"id": key, "label": label,
                      "status": "ok" if present else "failed" if required else "unknown",
                      "required": required})

    for command in ("bash", "uv"):
        add(command, command, bool(which(command)))
    # Download utilities do not gate the teleop installation summary.
    for command in ("ssh", "rsync"):
        add(command, f"{command}（设备/数据管理）", bool(which(command)), False)
    if not selected.demo:
        add("ip", "ip（机器人网口检测）", bool(which("ip")))
    add("config", "当前采集配置", (modes.TELEOP_DIR / selected.config).is_file())
    add("launcher", "原 ROS 环境脚本", (modes.TELEOP_DIR / "scripts/ros_environment.sh").is_file())
    add("python", "原遥操虚拟环境 Python", (modes.TELEOP_DIR / ".venv/bin/python").is_file())
    add("ros_setup", "ROS Jazzy setup", Path(ros_setup or "/opt/ros/jazzy/setup.bash").is_file())
    # Same precedence as launch: terminal CAPTURE_SETUP, then devices.json runtime.capture_setup.
    capture = env.get("CAPTURE_SETUP") or capture_setup
    capture_path = Path(capture).expanduser() if capture else (
        modes.TELEOP_DIR / "../../roboparty_capture/install/teleop_interfaces/setup.bash")
    add("capture", "本机录制接口 setup（录制时需要）", capture_path.is_file(), bool(capture))
    if not selected.demo:
        explicit = env.get("FASTRTPS_DEFAULT_PROFILES_FILE")
        dds = Path(explicit).expanduser() if explicit else modes.TELEOP_DIR / "configs/ros/fastdds_robot_link.xml"
        add("dds", "显式 DDS 文件" if explicit else "DDS 配置模板", dds.is_file())
    failed = [item["label"] for item in items if item["status"] == "failed"]
    optional = [item["label"] for item in items if item["status"] == "unknown"]
    message = "缺少：" + "、".join(failed) if failed else "基础文件与命令已找到"
    if optional:
        message += "；待准备：" + "、".join(optional)
    message += "。仅检查安装入口，不代表 ROS 接口、SDK 或 DDS 数据链路可用。"
    return {"status": "failed" if failed else "ok", "message": message, "items": items}
