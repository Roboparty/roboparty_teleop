"""Application paths and runtime configuration loaded from env and repo baselines."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import socket
from typing import Any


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
    auth_session_ttl_s: float = 12 * 3600.0
    auth_seat_grace_s: float = 300.0
    admin_password: str = "admin"
    admin_token: str = ""
    # Data module (backend/docs/data.md §1.3).
    remote_list_cache_ttl_s: float = 15.0
    cleanup_plan_ttl_s: float = 600.0
    replay_viewer_idle_timeout_s: float = 900.0
    replay_viewer_limit: int = 2
    ssh_connect_timeout_s: int = 5
    # B11 tasks & identity (backend/docs/tasks.md §1.3)
    task_source: str = "disabled"
    platform_url: str = ""
    platform_fixture: Path | None = None
    platform_mock_offline: bool = False
    station_id: str = ""
    account_id_override: str = ""
    account_name_override: str = ""
    tasks_sync_interval_s: float = 300.0
    tasks_sync_min_gap_s: float = 10.0
    tasks_stale_after_s: float = 86400.0
    tasks_due_soon_days: int = 1
    tasks_startup_sync_wait_s: float = 3.0
    report_retry_backoff_s: tuple[float, ...] = (30.0, 60.0, 120.0, 300.0, 900.0)
    platform_timeout_s: float = 10.0

    @property
    def platform_fixture_path(self) -> Path:
        return self.platform_fixture or (self.data_dir / "platform" / "fixture.json")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")


def _env_non_negative(name: str, default: float) -> float:
    """Read a non-negative number from the environment; reject anything else loudly at startup."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a non-negative number, got {raw!r}") from exc
    if value < 0 or value != value:
        raise ValueError(f"{name} must be a non-negative number, got {raw!r}")
    return value


def _read_transfer_defaults(teleop_dir: Path) -> dict[str, Any]:
    """Read rp_teleop's recording_transfer.json; a missing or malformed file yields no overrides."""
    path = teleop_dir / "configs" / "recording_transfer.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _robot_config(transfer: dict[str, Any]) -> RobotConfig:
    """Layer the robot target; precedence is env vars > recording_transfer.json > field defaults."""
    d = RobotConfig()
    raw_host = str(transfer.get("host", f"{d.user}@{d.host}"))
    user, host = raw_host.split("@", 1) if "@" in raw_host else (d.user, raw_host)

    raw_sessions = os.environ.get("RP_ROBOT_SESSIONS", "").strip()
    sessions = tuple(s.strip() for s in raw_sessions.split(",") if s.strip()) if raw_sessions else d.sessions

    return RobotConfig(
        user=os.environ.get("RP_ROBOT_USER", user),
        host=os.environ.get("RP_ROBOT_HOST", host),
        port=int(os.environ.get("RP_ROBOT_PORT", transfer.get("port", d.port))),
        remote_root=os.environ.get("RP_ROBOT_REMOTE_ROOT", str(transfer.get("remote_root", d.remote_root))),
        deploy_dir=os.environ.get("RP_ROBOT_DEPLOY_DIR", d.deploy_dir),
        ros_setup=os.environ.get("RP_ROBOT_ROS_SETUP", d.ros_setup),
        control_dds_profile=os.environ.get("RP_ROBOT_DDS_PROFILE") or d.control_dds_profile,
        domain_id=os.environ.get("ROS_DOMAIN_ID", d.domain_id),
        rmw_implementation=os.environ.get("RMW_IMPLEMENTATION", d.rmw_implementation),
        sessions=sessions,
    )


def load_config(
    *,
    mock_mode: bool | None = None,
    data_dir: Path | None = None,
    host: str | None = None,
    port: int | None = None,
    allow_lan: bool | None = None,
) -> AppConfig:
    """Resolve config; precedence is explicit arguments > env vars > repo baselines > field defaults."""
    backend_dir = Path(__file__).resolve().parents[2]
    app_dir = backend_dir.parent
    repo_root = app_dir.parent
    teleop_dir = Path(os.environ.get("RP_TELEOP_DIR", repo_root / "rp_teleop")).resolve()
    use_mock = mock_mode if mock_mode is not None else _env_flag("RP_APP_MOCK")
    configured_data = data_dir or os.environ.get("RP_APP_DATA_DIR")
    default_data = backend_dir / "data" / ("mock" if use_mock else "production")
    transfer = _read_transfer_defaults(teleop_dir)
    data_root = Path(configured_data or default_data).resolve()

    return AppConfig(
        repo_root=repo_root,
        backend_dir=backend_dir,
        teleop_dir=teleop_dir,
        data_dir=data_root,
        web_dist_dir=(app_dir / "frontend" / "web" / "dist").resolve(),
        pose_assets_dir=(teleop_dir / "docs" / "assets" / "pnlink_sop").resolve(),
        local_recordings_dir=_local_recordings_dir(transfer, teleop_dir, data_root, use_mock),
        host=host or os.environ.get("RP_APP_HOST", AppConfig.host),
        port=int(port if port is not None else os.environ.get("RP_APP_PORT", AppConfig.port)),
        allow_lan=allow_lan if allow_lan is not None else _env_flag("RP_APP_ALLOW_LAN"),
        mock_mode=use_mock,
        takeover_stop_enabled=_env_flag("RP_APP_TAKEOVER_STOP"),
        capture_setup=os.environ.get("CAPTURE_SETUP", AppConfig.capture_setup),
        pico_service_dir=Path(os.environ.get("RP_PICO_SERVICE_DIR", AppConfig.pico_service_dir)).expanduser(),
        pico_pc_server_ip=os.environ.get("RP_PICO_PC_SERVER_IP", AppConfig.pico_pc_server_ip).strip(),
        robot=_mock_robot_root(_robot_config(transfer), data_root) if use_mock else _robot_config(transfer),
        task_source=(os.environ.get("RP_TASK_SOURCE", "").strip().lower() or ("mock" if use_mock else AppConfig.task_source)),
        platform_url=os.environ.get("RP_PLATFORM_URL", "").strip(),
        platform_fixture=Path(os.environ["RP_PLATFORM_FIXTURE"]).expanduser() if os.environ.get("RP_PLATFORM_FIXTURE") else None,
        platform_mock_offline=_env_flag("RP_PLATFORM_MOCK_OFFLINE"),
        station_id=os.environ.get("RP_STATION_ID", "").strip() or socket.gethostname() or "station",
        account_id_override=os.environ.get("RP_APP_ACCOUNT_ID", "").strip(),
        account_name_override=os.environ.get("RP_APP_ACCOUNT_NAME", "").strip(),
        auth_session_ttl_s=_env_non_negative("RP_APP_AUTH_SESSION_TTL_H", AppConfig.auth_session_ttl_s / 3600.0) * 3600.0,
        auth_seat_grace_s=_env_non_negative("RP_APP_AUTH_SEAT_GRACE_S", AppConfig.auth_seat_grace_s),
        admin_password=os.environ.get("RP_APP_ADMIN_PASSWORD", AppConfig.admin_password),
        admin_token=os.environ.get("RP_APP_ADMIN_TOKEN", AppConfig.admin_token).strip(),
        remote_list_cache_ttl_s=float(os.environ.get("RP_DATA_REMOTE_CACHE_TTL_S", AppConfig.remote_list_cache_ttl_s)),
        cleanup_plan_ttl_s=float(os.environ.get("RP_DATA_CLEANUP_PLAN_TTL_S", AppConfig.cleanup_plan_ttl_s)),
        replay_viewer_idle_timeout_s=float(os.environ.get("RP_REPLAY_VIEWER_IDLE_S", AppConfig.replay_viewer_idle_timeout_s)),
    )


def _mock_robot_root(robot: RobotConfig, data_dir: Path) -> RobotConfig:
    """Mock mode keeps a local directory standing in for the robot recording root."""
    if os.environ.get("RP_ROBOT_REMOTE_ROOT"):
        return robot
    return replace(robot, remote_root=str(data_dir / "mock_robot_raw"))


def _local_recordings_dir(transfer: dict[str, Any], teleop_dir: Path, data_dir: Path, mock: bool) -> Path:
    """Resolve the local recordings root exactly as rp_teleop does, so both share `.transfer.lock`.

    Precedence: ``RP_LOCAL_RECORDINGS_DIR`` > isolated ``<data_dir>/mock_recordings`` in mock mode >
    ``recording_transfer.json`` ``local_root`` (relative paths resolve against ``teleop_dir``).
    """
    override = os.environ.get("RP_LOCAL_RECORDINGS_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if mock:
        return data_dir / "mock_recordings"
    configured = Path(str(transfer.get("local_root", "recordings"))).expanduser()
    return configured if configured.is_absolute() else (teleop_dir / configured).resolve()
