"""Application paths and runtime configuration loaded from env and repo baselines."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from typing import Any

import yaml


DEFAULT_WEARERS = ("张三", "李四", "王五", "赵六")
DEFAULT_MARK_TAGS = ("抖动", "输入超时", "手滑", "机器人异常", "其他")
RESTORE_NOTE = "复原只让目标回站姿, 不等于停机. 紧急情况请用板端手柄."
DEFAULT_PER_SEG_GB = 0.6


DEFAULT_ROBOT_SESSIONS = (
    "inference_session",
    "joy_session",
    "dexhand_session",
    "capture_session",
)


@dataclass(frozen=True)
class RobotConfig:
    user: str = "robo"
    host: str = "192.168.137.250"
    port: int = 22
    remote_root: str = "/home/robo/rp1_deploy_wbc/recordings/raw"
    deploy_dir: str = "/home/robo/rp1_deploy_wbc"
    ros_setup: str = "/opt/ros/jazzy/setup.bash"
    control_dds_profile: str = "assets/rt_fastdds_profile.xml"
    domain_id: str = "0"
    rmw_implementation: str = "rmw_fastrtps_cpp"
    sessions: tuple[str, ...] = DEFAULT_ROBOT_SESSIONS
    service_start_timeout_s: float = 360.0
    service_stop_timeout_s: float = 90.0
    service_check_timeout_s: float = 20.0


@dataclass(frozen=True)
class AppConfig:
    repo_root: Path
    app_dir: Path
    backend_dir: Path
    teleop_dir: Path
    data_dir: Path
    web_dist_dir: Path
    pose_assets_dir: Path
    local_recordings_dir: Path
    host: str = "127.0.0.1"
    port: int = 8090
    allow_lan: bool = False
    mock_mode: bool = False
    takeover_stop_enabled: bool = False
    capture_setup: str = ""
    ros_setup_local: str = "/opt/ros/humble/setup.bash"
    pico_service_dir: Path = Path("/opt/apps/roboticsservice")
    robot: RobotConfig = field(default_factory=RobotConfig)
    default_wearers: tuple[str, ...] = DEFAULT_WEARERS
    ack_ttl_s: float = 1800.0
    record_start_timeout_s: float = 45.0
    status_timeout_s: float = 3.0
    telemetry_stale_s: float = 2.0
    per_seg_gb: float = DEFAULT_PER_SEG_GB
    pico_pc_server_ip: str = ""


def _read_transfer_defaults(teleop_dir: Path) -> dict[str, Any]:
    path = teleop_dir / "configs" / "recording_transfer.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def read_pnlink_network(teleop_dir: Path) -> dict[str, Any]:
    """Read PN-Link network fields from rp_teleop baseline (server_ip is top-level under pn)."""
    path = teleop_dir / "configs" / "teleop" / "pnlink.yaml"
    if not path.is_file():
        return {"local_ip": "10.42.0.101", "local_port": 8002, "server_ip": "10.42.0.202", "server_port": 8080}
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        pn = doc.get("pn") or {}
        net = pn.get("network") or {}
        return {
            "local_ip": str(net.get("local_ip", "10.42.0.101")),
            "local_port": int(net.get("local_port", 8002)),
            "server_ip": str(pn.get("server_ip", net.get("server_ip", "10.42.0.202"))),
            "server_port": int(pn.get("server_port", net.get("server_port", 8080))),
        }
    except (OSError, ValueError, yaml.YAMLError):
        return {"local_ip": "10.42.0.101", "local_port": 8002, "server_ip": "10.42.0.202", "server_port": 8080}


def read_device_transition_ms(teleop_dir: Path, device: str) -> int:
    """Read body transition_ms from the baseline config (defaults to 2000 ms)."""
    cfg_name = "pnlink.yaml" if device == "pnlink" else "pico.yaml"
    path = teleop_dir / "configs" / "teleop" / cfg_name
    if not path.is_file():
        return 2000
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        transitions = (doc.get("runtime") or {}).get("transition_ms") or {}
        return max(int(float(transitions.get("body", 2000))), int(float(transitions.get("left", 300))), int(float(transitions.get("right", 300))))
    except (OSError, ValueError, yaml.YAMLError):
        return 2000


def load_config(
    *,
    mock_mode: bool | None = None,
    data_dir: Path | None = None,
    host: str | None = None,
    port: int | None = None,
    allow_lan: bool | None = None,
) -> AppConfig:
    backend_dir = Path(__file__).resolve().parents[2]
    app_dir = backend_dir.parent
    repo_root = app_dir.parent
    teleop_dir = Path(os.environ.get("RP_TELEOP_DIR", repo_root / "rp_teleop")).resolve()
    env_mock = os.environ.get("RP_APP_MOCK", "").lower() in ("1", "true", "yes")
    use_mock = mock_mode if mock_mode is not None else env_mock
    configured_data = data_dir or os.environ.get("RP_APP_DATA_DIR")
    default_data = backend_dir / "data" / ("mock" if use_mock else "production")
    resolved_data = Path(configured_data or default_data).resolve()
    transfer = _read_transfer_defaults(teleop_dir)

    raw_host = str(transfer.get("host", "robo@192.168.137.250"))
    if "@" in raw_host:
        robot_user, robot_host = raw_host.split("@", 1)
    else:
        robot_user, robot_host = "robo", raw_host

    raw_sessions = os.environ.get("RP_ROBOT_SESSIONS", "").strip()
    robot_sessions = (
        tuple(s.strip() for s in raw_sessions.split(",") if s.strip())
        if raw_sessions
        else DEFAULT_ROBOT_SESSIONS
    )

    robot = RobotConfig(
        user=os.environ.get("RP_ROBOT_USER", robot_user),
        host=os.environ.get("RP_ROBOT_HOST", robot_host),
        port=int(os.environ.get("RP_ROBOT_PORT", transfer.get("port", 22))),
        remote_root=os.environ.get("RP_ROBOT_REMOTE_ROOT", str(transfer.get("remote_root", "/home/robo/rp1_deploy_wbc/recordings/raw"))),
        deploy_dir=os.environ.get("RP_ROBOT_DEPLOY_DIR", "/home/robo/rp1_deploy_wbc"),
        ros_setup=os.environ.get("RP_ROBOT_ROS_SETUP", "/opt/ros/jazzy/setup.bash"),
        control_dds_profile=os.environ.get("RP_ROBOT_DDS_PROFILE", "assets/rt_fastdds_profile.xml"),
        domain_id=os.environ.get("ROS_DOMAIN_ID", "0"),
        rmw_implementation=os.environ.get("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp"),
        sessions=robot_sessions,
    )

    local_rec_rel = str(transfer.get("local_root", "recordings"))
    local_recordings_dir = (
        Path(local_rec_rel)
        if Path(local_rec_rel).is_absolute()
        else (repo_root / local_rec_rel).resolve()
    )

    env_lan = os.environ.get("RP_APP_ALLOW_LAN", "").lower() in ("1", "true", "yes")

    return AppConfig(
        repo_root=repo_root,
        app_dir=app_dir,
        backend_dir=backend_dir,
        teleop_dir=teleop_dir,
        data_dir=resolved_data,
        web_dist_dir=(app_dir / "frontend" / "web" / "dist").resolve(),
        pose_assets_dir=(teleop_dir / "docs" / "assets" / "pnlink_sop").resolve(),
        local_recordings_dir=local_recordings_dir,
        host=host or os.environ.get("RP_APP_HOST", "127.0.0.1"),
        port=int(port if port is not None else os.environ.get("RP_APP_PORT", "8090")),
        allow_lan=allow_lan if allow_lan is not None else env_lan,
        mock_mode=use_mock,
        takeover_stop_enabled=os.environ.get("RP_APP_TAKEOVER_STOP", "").lower() in ("1", "true", "yes"),
        capture_setup=os.environ.get("CAPTURE_SETUP", ""),
        pico_service_dir=Path(os.environ.get("RP_PICO_SERVICE_DIR", "/opt/apps/roboticsservice")).expanduser(),
        pico_pc_server_ip=os.environ.get("RP_PICO_PC_SERVER_IP", "").strip(),
        robot=robot,
    )
