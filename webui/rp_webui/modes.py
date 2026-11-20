"""Capture modes and launch preparation.

Existing rp_teleop configs are only read. When the console starts teleop it
writes a copy under webui/runtime/ whose relative paths are made absolute and
whose recording section is inlined with the operator's task name.
"""

from dataclasses import dataclass, field
import copy
import os
from pathlib import Path
import re

import yaml

WEBUI_DIR = Path(__file__).resolve().parents[1]
TELEOP_DIR = Path(os.environ.get("RP_TELEOP_DIR", WEBUI_DIR.parent / "rp_teleop")).resolve()
RUNTIME_DIR = WEBUI_DIR / "runtime"
LOG_DIR = WEBUI_DIR / "logs"
LAUNCHER = WEBUI_DIR / "scripts" / "launch_teleop.sh"

TASK_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

# Keys in a teleop YAML whose string values are paths relative to that YAML.
PATH_KEYS = ("robot", "hands", "body", "controller", "dexpilot", "dj06", "gamepad", "recording")


@dataclass(frozen=True)
class Mode:
    id: str
    label: str
    description: str
    config: str  # Relative to TELEOP_DIR.
    extras: tuple
    source: str  # "pn" or "pico"
    preview_port: int
    demo: bool = False
    env: dict = field(default_factory=dict)
    checklist: tuple = ()


COMMON_CHECKS = (
    "机器人已上电、板端程序已启动；在“机器人电机与推理”中使能并观察双手回零完成，按需做左手／右手测试，再身体复位、开始推理",
    "急停有人看守，机器人支撑就位，周围留出动作空间",
)

MODES = (
    Mode("pnlink", "PN-Link 动捕", "动捕服驱动身体和双手骨骼",
         "configs/teleop/pnlink.yaml", ("pn", "dexpilot"), "pn", 8083,
         checklist=("动捕主节点已接充电宝和网线，网络已连通",
                    "动捕服已穿好，所有传感器亮灯",
                    *COMMON_CHECKS)),
    Mode("pico_controller", "PICO 手柄", "PICO 驱动身体，手柄扳机控制手部开合",
         "configs/teleop/pico.yaml", ("gmr",), "pico", 8082,
         checklist=("PC Service 已运行",
                    "头显内已完成身体校准，客户端显示 WORKING",
                    *COMMON_CHECKS)),
    # Same isolation as docs/OPERATIONS.md: local-only ROS on a test domain.
    Mode("pn_demo", "演示（不接设备）", "播放内置样例动作，用于熟悉界面，不连接机器人",
         "configs/teleop/pn_demo.yaml", ("pn", "dexpilot"), "pn", 8083, demo=True,
         env={"ROS_LOCALHOST_ONLY": "1", "ROS_DOMAIN_ID": "166", "FASTRTPS_DEFAULT_PROFILES_FILE": None},
         checklist=("演示模式只在本机运行，不会控制机器人，也不会录制",)),
)
MODES_BY_ID = {m.id: m for m in MODES}


def _load(path):
    with Path(path).open(encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件格式不对：{path}")
    return data


def capture_setup_path(value):
    """Configured capture interface setup; relative paths are relative to the webui directory."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else WEBUI_DIR / path


CAPTURE_SOURCE_TEXT = {
    "terminal": "终端环境变量 CAPTURE_SETUP",
    "config": "devices.json 的 runtime.capture_setup",
    "auto": "自动识别 webui/runtime/capture-interface",
    "default": "默认安装位置",
}


@dataclass(frozen=True)
class CaptureSetup:
    path: Path
    source: str  # terminal / config / auto / default
    explicit: bool  # an explicitly configured path must exist


def resolve_capture_setup(environ=None, configured=None):
    """Same precedence as launch: terminal, devices.json, webui/runtime link, then the default install."""
    explicit = (environ or {}).get("CAPTURE_SETUP")
    if explicit:
        return CaptureSetup(capture_setup_path(explicit).resolve(), "terminal", True)
    if configured:
        return CaptureSetup(capture_setup_path(configured).resolve(), "config", True)
    automatic = (RUNTIME_DIR / "capture-interface" / "setup.bash").resolve()
    if automatic.is_file():
        return CaptureSetup(automatic, "auto", False)
    # The launcher finds this relative to rp_teleop; only report it, never require it.
    return CaptureSetup((TELEOP_DIR / "../../roboparty_capture/install/teleop_interfaces/setup.bash").resolve(),
                        "default", False)


def default_task():
    try:
        return str(_load(TELEOP_DIR / "configs/recording/rp1.yaml").get("task", "teleop"))
    except (OSError, ValueError, yaml.YAMLError):
        return "teleop"


def public_modes():
    """Mode descriptions for the page; availability is checked on this machine."""
    rows = []
    for m in MODES:
        available = (TELEOP_DIR / m.config).is_file()
        rows.append({
            "id": m.id, "label": m.label, "description": m.description, "source": m.source,
            "preview_port": m.preview_port, "demo": m.demo,
            "checklist": list(m.checklist), "available": available,
            "reason": "" if available else "找不到对应配置文件",
        })
    return rows


def runtime_config(mode, task, *, teleop_dir=None, out_dir=None):
    """Write the per-run config copy and return its path."""
    teleop_dir = Path(teleop_dir or TELEOP_DIR)
    out_dir = Path(out_dir or RUNTIME_DIR)
    source = (teleop_dir / mode.config).resolve()
    base = source.parent
    doc = copy.deepcopy(_load(source))
    for key in PATH_KEYS:
        if isinstance(doc.get(key), str):
            doc[key] = str((base / doc[key]).resolve())
    provider = doc.get("pn", {}).get("provider") if isinstance(doc.get("pn"), dict) else None
    if isinstance(provider, dict) and isinstance(provider.get("path"), str):
        provider["path"] = str((base / provider["path"]).resolve())
    logging = doc.get("logging")
    if not isinstance(logging, dict):
        logging = doc["logging"] = {}
    logging["performance_dir"] = str((base / logging.get("performance_dir", "../../logs/performance")).resolve())
    recording = doc.get("recording", {})
    if isinstance(recording, str):
        recording = _load(recording)
    recording = dict(recording or {})
    recording["task"] = task
    doc["recording"] = recording
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{mode.id}.yaml"
    header = (f"# 由网页控制台自动生成，每次开始遥操时覆盖；请勿手动修改。\n"
              f"# 来源：{source}\n")
    target.write_text(header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


@dataclass(frozen=True)
class LaunchOptions:
    mode: Mode
    dj06: bool
    gamepad: bool
    publish: bool
    recording: bool
    task: str

    @classmethod
    def parse(cls, payload):
        mode = MODES_BY_ID.get(str(payload.get("mode", "")))
        if mode is None:
            raise ValueError("请选择采集方式")
        if not (TELEOP_DIR / mode.config).is_file():
            raise ValueError(f"找不到配置文件：{mode.config}")
        for key in ("dj06", "gamepad", "publish", "recording"):
            if key in payload and not isinstance(payload[key], bool):
                raise ValueError(f"{key} 必须是布尔值")
        task = str(payload.get("task") or default_task()).strip()
        recording = bool(payload.get("recording")) and not mode.demo
        if recording and not TASK_PATTERN.match(task):
            raise ValueError("任务名只能使用英文字母、数字、下划线和短横线，最长 64 个字符")
        return cls(mode=mode, dj06=bool(payload.get("dj06")), gamepad=bool(payload.get("gamepad")),
                   publish=bool(payload.get("publish")), recording=recording, task=task)

    def flags(self):
        flags = []
        if self.dj06:
            flags.append("--dj06")
        if self.gamepad:
            flags.append("--gamepad")
        if self.publish:
            flags.append("--publish")
        if self.recording:
            flags.append("--recording")
        return flags

    def public(self):
        return {"mode": self.mode.id, "mode_label": self.mode.label, "source": self.mode.source,
                "demo": self.mode.demo, "dj06": self.dj06, "gamepad": self.gamepad,
                "publish": self.publish, "recording": self.recording, "task": self.task}
