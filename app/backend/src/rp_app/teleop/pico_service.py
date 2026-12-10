"""XRoboToolkit PC Service (RoboticsServiceProcess) detection and guarded startup."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Callable, Literal


PicoServiceState = Literal["unknown", "not_installed", "stopped", "starting", "running", "failed"]

DEFAULT_BINARY_NAME = "RoboticsServiceProcess"
_IP_ADDR_RE = re.compile(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+/\d+)")
_ROUTE_DEVICE_RE = re.compile(r"\bdev\s+(\S+)")
_ROUTE_METRIC_RE = re.compile(r"\bmetric\s+(\d+)\b")
_VIRTUAL_IFACE_PREFIXES = ("docker", "br-", "virbr", "veth", "tun", "tap", "Meta", "tailscale", "wg")
_EXCLUDED_NETWORKS = (ipaddress.IPv4Network("10.42.0.0/24"), ipaddress.IPv4Network("198.18.0.0/15"))


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class PicoServiceFact:
    installed: bool = False
    state: PicoServiceState = "unknown"
    managed_by_app: bool = False
    pids: tuple[int, ...] = ()
    service_dir: str = "/opt/apps/roboticsservice"
    pc_server_ips: tuple[str, ...] = ()
    checked_at: str = ""
    message: str = ""
    log_path: str | None = None


def find_running_pico_service_pids(binary_name: str = DEFAULT_BINARY_NAME) -> tuple[int, ...]:
    """Scan /proc for live (non-zombie) instances of RoboticsServiceProcess."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return ()
    self_pid = os.getpid()
    found: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == self_pid:
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat_txt.rfind(")")
            if rparen != -1:
                fields = stat_txt[rparen + 2 :].split()
                if fields and fields[0] == "Z":
                    continue
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            cmdline_raw = (entry / "cmdline").read_bytes()
            argv0 = cmdline_raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore") if cmdline_raw else ""
        except OSError:
            continue
        if Path(argv0).name == binary_name or comm == binary_name[:15]:
            found.append(pid)
    return tuple(sorted(found))


def _read_ipv4_ip_output(*args: str) -> str:
    try:
        proc = subprocess.run(
            ["ip", "-4", "-o", *args],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def detect_pc_server_ips(robot_host: str = "192.168.137.250", preferred_ip: str = "") -> tuple[str, ...]:
    """Rank local IPv4 candidates for a headset on the capture LAN."""
    addresses: list[tuple[str, ipaddress.IPv4Interface]] = []
    for line in _read_ipv4_ip_output("addr", "show", "up").splitlines():
        match = _IP_ADDR_RE.match(line.strip())
        if not match:
            continue
        iface, cidr = match.groups()
        iface = iface.split("@", 1)[0]
        if iface.startswith(_VIRTUAL_IFACE_PREFIXES):
            continue
        try:
            addresses.append((iface, ipaddress.IPv4Interface(cidr)))
        except ValueError:
            continue

    robot_networks: set[ipaddress.IPv4Network] = set()
    try:
        robot_ip = ipaddress.IPv4Address(robot_host)
    except ValueError:
        pass
    else:
        robot_networks = {addr.network for _, addr in addresses if robot_ip in addr.network}
        if not robot_networks:
            robot_networks.add(ipaddress.IPv4Network(f"{robot_ip}/24", strict=False))

    candidates: list[tuple[str, ipaddress.IPv4Address]] = []
    for iface, addr in addresses:
        ip = addr.ip
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            continue
        if any(ip in net for net in robot_networks) or any(ip in net for net in _EXCLUDED_NETWORKS):
            continue
        candidates.append((iface, ip))
    if not candidates:
        return ()

    default_metrics: dict[str, int] = {}
    for line in _read_ipv4_ip_output("route", "show", "default").splitlines():
        device = _ROUTE_DEVICE_RE.search(line)
        if not device or "linkdown" in line.split():
            continue
        iface = device[1]
        route_metric = _ROUTE_METRIC_RE.search(line)
        metric = int(route_metric[1]) if route_metric else 0
        default_metrics[iface] = min(metric, default_metrics.get(iface, metric))

    def rank(candidate: tuple[str, ipaddress.IPv4Address]) -> tuple[bool, int, float, int]:
        iface, ip = candidate
        iface_rank = 2
        if iface.startswith("wl"):
            iface_rank = 0
        elif iface.startswith(("en", "eth")):
            iface_rank = 1
        return str(ip) != preferred_ip, iface_rank, default_metrics.get(iface, float("inf")), int(ip)

    return tuple(dict.fromkeys(str(ip) for _, ip in sorted(candidates, key=rank)))


def build_pico_service_env(service_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Mirror /opt/apps/roboticsservice/runService.sh environment setup."""
    env = dict(os.environ if base_env is None else base_env)
    d = str(service_dir)

    ld_parts = [p for p in env.get("LD_LIBRARY_PATH", "").split(os.pathsep) if p]
    for extra in (d, str(service_dir / "lib"), str(service_dir / "SDK" / "x64")):
        if extra not in ld_parts:
            ld_parts.append(extra)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(ld_parts)

    qt_plugins = [p for p in env.get("QT_PLUGIN_PATH", "").split(os.pathsep) if p]
    plugins_dir = f"{d}/plugins/"
    if plugins_dir not in qt_plugins:
        qt_plugins.insert(0, plugins_dir)
    env["QT_PLUGIN_PATH"] = os.pathsep.join(qt_plugins)

    qt_qml = [p for p in env.get("QT_QML_PATH", "").split(os.pathsep) if p]
    qml_dir = f"{d}/qml/"
    if qml_dir not in qt_qml:
        qt_qml.insert(0, qml_dir)
    env["QT_QML_PATH"] = os.pathsep.join(qt_qml)
    return env


def _read_log_tail(log_path: Path, max_chars: int = 240) -> str:
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    tail = " | ".join(lines[-3:])
    return tail[-max_chars:]


class BasePicoPcServiceManager:
    """Common interface for real and mock XRoboToolkit PC Service managers."""

    def __init__(self, service_dir: Path) -> None:
        self.service_dir = service_dir
        self._fact = PicoServiceFact(service_dir=str(service_dir))

    def current_fact(self) -> PicoServiceFact:
        return self._fact

    async def check(self) -> PicoServiceFact:
        raise NotImplementedError

    async def ensure_running(self) -> PicoServiceFact:
        raise NotImplementedError

    async def close(self) -> None:
        return None


class PicoPcServiceManager(BasePicoPcServiceManager):
    """Detects and starts /opt/apps/roboticsservice/RoboticsServiceProcess safely (single-instance)."""

    def __init__(
        self,
        service_dir: Path,
        log_dir: Path,
        *,
        robot_host: str = "192.168.137.250",
        preferred_ip: str = "",
        binary_name: str = DEFAULT_BINARY_NAME,
        startup_verify_s: float = 0.8,
        pid_finder: Callable[[], tuple[int, ...]] | None = None,
        ip_finder: Callable[[], tuple[str, ...]] | None = None,
        launcher: Callable[[list[str], Path, dict[str, str], Path], subprocess.Popen[bytes]] | None = None,
    ) -> None:
        super().__init__(service_dir)
        self._log_dir = log_dir
        self._binary_name = binary_name
        self._startup_verify_s = max(0.0, startup_verify_s)
        self._pid_finder = pid_finder or (lambda: find_running_pico_service_pids(self._binary_name))
        self._ip_finder = ip_finder or (lambda: detect_pc_server_ips(robot_host, preferred_ip))
        self._launcher = launcher
        self._lock = asyncio.Lock()
        self._owned_pid: int | None = None
        self._last_log_path: str | None = None

    @property
    def binary_path(self) -> Path:
        return self.service_dir / self._binary_name

    def _probe_sync(self) -> PicoServiceFact:
        installed = self.binary_path.is_file()
        pids = self._pid_finder()
        ips = self._ip_finder()
        checked_at = _utc_iso()

        if pids:
            managed = self._owned_pid is not None and self._owned_pid in pids
            if not managed:
                self._owned_pid = None
            msg = (
                f"PC Service 运行中 (PID {pids[0]}, 由本应用启动)"
                if managed
                else f"PC Service 运行中 (PID {pids[0]}, 外部已启动)"
            )
            return PicoServiceFact(
                installed=installed or True,
                state="running",
                managed_by_app=managed,
                pids=pids,
                service_dir=str(self.service_dir),
                pc_server_ips=ips,
                checked_at=checked_at,
                message=msg,
                log_path=self._last_log_path if managed else None,
            )

        self._owned_pid = None
        if not installed:
            return PicoServiceFact(
                installed=False,
                state="not_installed",
                managed_by_app=False,
                pids=(),
                service_dir=str(self.service_dir),
                pc_server_ips=ips,
                checked_at=checked_at,
                message=f"未检测到 {self.binary_path}, 请按 README 安装 XRoboToolkit PC Service (.deb).",
                log_path=None,
            )

        return PicoServiceFact(
            installed=True,
            state="stopped",
            managed_by_app=False,
            pids=(),
            service_dir=str(self.service_dir),
            pc_server_ips=ips,
            checked_at=checked_at,
            message="PC Service 未运行, 头显 XRoboToolkit 客户端将无法连接.",
            log_path=self._last_log_path,
        )

    async def check(self) -> PicoServiceFact:
        async with self._lock:
            self._fact = await asyncio.to_thread(self._probe_sync)
            return self._fact

    async def ensure_running(self) -> PicoServiceFact:
        async with self._lock:
            fact = await asyncio.to_thread(self._probe_sync)
            if fact.state in ("running", "not_installed"):
                self._fact = fact
                return fact

            self._fact = PicoServiceFact(
                installed=True,
                state="starting",
                managed_by_app=False,
                pids=(),
                service_dir=str(self.service_dir),
                pc_server_ips=fact.pc_server_ips,
                checked_at=_utc_iso(),
                message="正在启动 XRoboToolkit PC Service…",
                log_path=self._last_log_path,
            )

            log_path = self._log_dir / time.strftime("pico-service_%Y%m%d_%H%M%S.log")
            env = build_pico_service_env(self.service_dir)
            argv = [str(self.binary_path)]

            try:
                proc = await asyncio.to_thread(self._spawn, argv, self.service_dir, env, log_path)
            except OSError as exc:
                self._fact = PicoServiceFact(
                    installed=True,
                    state="failed",
                    managed_by_app=False,
                    pids=(),
                    service_dir=str(self.service_dir),
                    pc_server_ips=fact.pc_server_ips,
                    checked_at=_utc_iso(),
                    message=f"无法启动 PC Service: {exc}",
                    log_path=str(log_path),
                )
                return self._fact

            self._owned_pid = proc.pid
            self._last_log_path = str(log_path)

            deadline = time.monotonic() + self._startup_verify_s
            while time.monotonic() < deadline:
                rc = proc.poll()
                if rc is not None:
                    tail = _read_log_tail(log_path)
                    detail = f"PC Service 启动后退出 (退出码 {rc})" + (f": {tail}" if tail else "")
                    self._owned_pid = None
                    self._fact = PicoServiceFact(
                        installed=True,
                        state="failed",
                        managed_by_app=False,
                        pids=(),
                        service_dir=str(self.service_dir),
                        pc_server_ips=fact.pc_server_ips,
                        checked_at=_utc_iso(),
                        message=detail,
                        log_path=str(log_path),
                    )
                    return self._fact
                await asyncio.sleep(0.1)

            rc = proc.poll()
            if rc is not None:
                tail = _read_log_tail(log_path)
                detail = f"PC Service 启动后退出 (退出码 {rc})" + (f": {tail}" if tail else "")
                self._owned_pid = None
                self._fact = PicoServiceFact(
                    installed=True,
                    state="failed",
                    managed_by_app=False,
                    pids=(),
                    service_dir=str(self.service_dir),
                    pc_server_ips=fact.pc_server_ips,
                    checked_at=_utc_iso(),
                    message=detail,
                    log_path=str(log_path),
                )
                return self._fact

            pids = await asyncio.to_thread(self._pid_finder)
            if proc.pid not in pids:
                pids = tuple(sorted({*pids, proc.pid}))
            ips = await asyncio.to_thread(self._ip_finder)
            self._fact = PicoServiceFact(
                installed=True,
                state="running",
                managed_by_app=True,
                pids=pids,
                service_dir=str(self.service_dir),
                pc_server_ips=ips,
                checked_at=_utc_iso(),
                message=f"PC Service 已启动 (PID {proc.pid})",
                log_path=str(log_path),
            )
            return self._fact

    def _spawn(self, argv: list[str], cwd: Path, env: dict[str, str], log_path: Path) -> subprocess.Popen[bytes]:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if self._launcher is not None:
            return self._launcher(argv, cwd, env, log_path)
        with log_path.open("ab") as fh:
            return subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )


class MockPicoPcServiceManager(BasePicoPcServiceManager):
    """In-memory PC Service simulator for --mock mode and automated tests."""

    def __init__(
        self,
        service_dir: Path = Path("/opt/apps/roboticsservice"),
        *,
        initial_state: PicoServiceState = "stopped",
        installed: bool = True,
        pc_server_ips: tuple[str, ...] = ("192.168.31.100",),
        fail_start: bool = False,
    ) -> None:
        super().__init__(service_dir)
        self._installed = installed
        self._state: PicoServiceState = "not_installed" if not installed else initial_state
        self._managed = False
        self._ips = pc_server_ips
        self._fail_start = fail_start
        self.start_calls = 0
        self.check_calls = 0
        self._fact = self._make_fact()

    def _make_fact(self) -> PicoServiceFact:
        pids = (42420,) if self._state == "running" else ()
        if self._state == "running":
            msg = "PC Service 已启动 (模拟)" if self._managed else "PC Service 运行中 (模拟)"
        elif self._state == "not_installed":
            msg = f"未检测到 {self.service_dir / DEFAULT_BINARY_NAME}, 请按 README 安装 XRoboToolkit PC Service (.deb)."
        elif self._state == "failed":
            msg = "PC Service 启动失败 (模拟)"
        else:
            msg = "PC Service 未运行, 头显 XRoboToolkit 客户端将无法连接."
        return PicoServiceFact(
            installed=self._installed,
            state=self._state,
            managed_by_app=self._managed,
            pids=pids,
            service_dir=str(self.service_dir),
            pc_server_ips=self._ips,
            checked_at=_utc_iso(),
            message=msg,
        )

    async def check(self) -> PicoServiceFact:
        self.check_calls += 1
        self._fact = self._make_fact()
        return self._fact

    async def ensure_running(self) -> PicoServiceFact:
        self.start_calls += 1
        if not self._installed:
            self._state = "not_installed"
            self._fact = self._make_fact()
            return self._fact
        if self._state == "running":
            self._fact = self._make_fact()
            return self._fact
        if self._fail_start:
            self._state = "failed"
            self._fact = self._make_fact()
            return self._fact
        self._state = "running"
        self._managed = True
        self._fact = self._make_fact()
        return self._fact
