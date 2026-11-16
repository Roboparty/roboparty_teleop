#!/usr/bin/env python3
"""Finite, isolated lifecycle check for XRoboToolkit PC Service.

This wrapper is meant to be started by preview_start.  The outer process only
binds a small read-only HTTP status endpoint on 127.0.0.1.  The actual service
is started by an inner harness inside a fresh user+network namespace whose only
interface is ``lo``.  HOME and XDG_* point into the runtime directory, while
TMPDIR is a short 0700 ``/tmp/rp-pc-*`` directory so QLocalServer stays below
the Unix socket path limit; the harness removes only that directory.
Each run writes under ``logs/runs/<run_id>/`` and is kept for later review.

What is checked:
  1. first start becomes ready on 127.0.0.1:60061
  2. a second instance exits without creating a second listener
  3. SIGTERM removes the process and releases the gRPC port
  4. a restart succeeds after the stale lock file is left behind

What is deliberately not claimed:
  * graceful shutdown (the service has no signal handler)
  * PICO device discovery/data paths (no device is present or emulated)
  * WebUI automatic PC Service management (still disabled)

Run through preview_start (recommended):
  python3.12 -I webui/dev/pc_service_check.py \
      --runtime webui/runtime/pc-service-check-H71bKMmg --port 18095

The same command can be used with --exit-after-test for a one-shot review run;
it is not used while the preview server is managing the wrapper.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SERVICE_NAME = "RoboticsServiceProcess"
GRPC_PORT = 60061
TCP_PORT = 63901
DEFAULT_PORT = 18095


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dir(path: Path, mode: int | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if mode is not None:
        path.chmod(mode)
    return path


def make_short_tmpdir(run_id: str) -> Path:
    """Create a short 0700 TMPDIR so QLocalServer stays below sockaddr_un limits."""
    tmpdir = Path(tempfile.mkdtemp(prefix=f"rp-pc-{run_id[-6:]}-", dir="/tmp"))
    tmpdir.chmod(0o700)
    return tmpdir


def remove_own_tmpdir(tmpdir: Path) -> bool:
    """Remove only a /tmp/rp-pc-* directory created by this harness."""
    try:
        if tmpdir.is_symlink() or tmpdir.parent.resolve() != Path("/tmp"):
            return False
        if not tmpdir.name.startswith("rp-pc-"):
            return False
    except OSError:
        return False
    shutil.rmtree(tmpdir, ignore_errors=True)
    return not tmpdir.exists()


def tail(path: Path, lines: int = 80) -> list[str]:
    try:
        data = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return data[-lines:]


def read_text(path: Path, limit: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def netns_id() -> str:
    return os.readlink("/proc/self/ns/net")


def run_command(argv: list[str], *, env: dict[str, str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_port(port: int, deadline: float) -> float:
    started = time.monotonic()
    while time.monotonic() < deadline:
        if port_open(port):
            return time.monotonic() - started
        time.sleep(0.05)
    raise TimeoutError(f"127.0.0.1:{port} did not become ready in time")


def wait_port_closed(port: int, deadline: float) -> float:
    started = time.monotonic()
    while time.monotonic() < deadline:
        if not port_open(port):
            return time.monotonic() - started
        time.sleep(0.05)
    raise TimeoutError(f"127.0.0.1:{port} still accepts connections")


def service_pids(namespace: str) -> list[int]:
    """Return PIDs of RoboticsServiceProcess in *namespace*.

    /proc/<pid>/comm is truncated to 15 bytes, so compare cmdline argv[0].
    """
    result: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            argv0 = (entry / "cmdline").read_bytes().split(b"\0", 1)[0]
            if not argv0:
                continue
            if Path(argv0.decode("utf-8", "replace")).name != SERVICE_NAME:
                continue
            if os.readlink(entry / "ns/net") != namespace:
                continue
        except (OSError, ValueError):
            continue
        result.append(pid)
    return sorted(result)


def build_isolated_env(runtime: Path, run_id: str, tmpdir: Path) -> dict[str, str]:
    bin_dir = runtime / "src" / "RoboticsService" / "bin"
    qt_root = runtime / "Qt" / "6.6.3" / "gcc_64"
    isolated = runtime / "isolated" / run_id
    home = ensure_dir(isolated / "home")
    xdg_data = ensure_dir(isolated / "xdg-data")
    xdg_config = ensure_dir(isolated / "xdg-config")
    xdg_cache = ensure_dir(isolated / "xdg-cache")
    xdg_runtime = ensure_dir(isolated / "xdg-runtime", 0o700)
    env = {
        "HOME": str(home),
        "XDG_DATA_HOME": str(xdg_data),
        "XDG_CONFIG_HOME": str(xdg_config),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_RUNTIME_DIR": str(xdg_runtime),
        "TMPDIR": str(tmpdir),
        "PATH": "/usr/sbin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "LD_LIBRARY_PATH": f"{bin_dir}:{qt_root / 'lib'}",
        "QT_PLUGIN_PATH": str(qt_root / "plugins"),
        "QT_QPA_PLATFORM": "offscreen",
    }
    for name in (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
        "SSH_AUTH_SOCK",
        "XAUTHORITY",
        "PULSE_SERVER",
        "LD_PRELOAD",
    ):
        env.pop(name, None)
    return env


class LifecycleFailure(RuntimeError):
    pass


def record(result: dict[str, Any], name: str, details: dict[str, Any], *, ok: bool = True) -> None:
    result["checks"].append({"name": name, "ok": ok, "details": details})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(details, ensure_ascii=False)[:800]}", flush=True)
    if not ok:
        raise LifecycleFailure(name)


def start_service(bin_dir: Path, logs_dir: Path, label: str, env: dict[str, str]) -> tuple[subprocess.Popen[bytes], Any, Path]:
    log_path = logs_dir / f"service-{label}.log"
    handle = log_path.open("wb", buffering=0)
    proc = subprocess.Popen(
        [str(bin_dir / SERVICE_NAME)],
        cwd=str(bin_dir),
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
        # Do not create a new session: the outer wrapper can kill the whole
        # process group if the inner harness is interrupted.
    )
    return proc, handle, log_path


def stop_process(proc: subprocess.Popen[bytes], timeout: float = 10) -> int | None:
    if proc.poll() is not None:
        return proc.returncode
    proc.terminate()
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return None


def run_inner(args: argparse.Namespace) -> int:
    runtime = Path(args.runtime).resolve()
    bin_dir = runtime / "src" / "RoboticsService" / "bin"
    logs_root = ensure_dir(runtime / "logs")
    started_at = utc_now()
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_logs_dir = ensure_dir(logs_root / "runs" / run_id)
    result_path = run_logs_dir / "lifecycle-result.json"
    isolated_root = runtime / "isolated" / run_id
    xdg_data = isolated_root / "xdg-data"
    result: dict[str, Any] = {
        "mode": "inside",
        "status": "failed",
        "run_id": run_id,
        "isolated_root": str(isolated_root),
        "started_at": started_at,
        "finished_at": None,
        "runtime": str(runtime),
        "source_commit": read_text(logs_root / "source-commit.txt").strip(),
        "checks": [],
        "logs": {"run_dir": str(run_logs_dir)},
        "limitations": [
            "SIGTERM is abrupt; graceful shutdown/deinit is not claimed.",
            "No PICO device is present; device discovery and data paths are not exercised.",
            "Only loopback exists in the network namespace; no host or LAN traffic is tested.",
            "WebUI automatic PC Service management remains disabled.",
        ],
    }
    procs: list[tuple[subprocess.Popen[bytes], Any]] = []
    short_tmpdir: Path | None = None

    def write_result(status: str) -> None:
        result["status"] = status
        result["finished_at"] = utc_now()
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def interrupted(_signum: int, _frame: Any) -> None:
        raise LifecycleFailure("interrupted by signal")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)

    try:
        if os.geteuid() != 0:
            raise LifecycleFailure("inner harness must run as mapped root inside a user namespace")
        inside_ns = netns_id()
        if inside_ns == args.host_netns:
            raise LifecycleFailure("network namespace isolation failed: inner netns equals host netns")

        ip_up = run_command(["ip", "link", "set", "lo", "up"], env={"PATH": "/usr/sbin:/usr/bin:/bin"})
        if ip_up.returncode != 0:
            raise LifecycleFailure(f"could not bring lo up: {ip_up.stderr.strip()}")
        interfaces = sorted(name for _, name in socket.if_nameindex())
        if interfaces != ["lo"]:
            raise LifecycleFailure(f"expected only lo in netns, got {interfaces!r}")

        short_tmpdir = make_short_tmpdir(run_id)
        result["tmpdir"] = {
            "path": str(short_tmpdir),
            "mode": oct(short_tmpdir.stat().st_mode & 0o777),
            "path_bytes": len(str(short_tmpdir).encode("utf-8")),
        }
        env = build_isolated_env(runtime, run_id, short_tmpdir)
        service = bin_dir / SERVICE_NAME
        if not service.is_file() or not os.access(service, os.X_OK):
            raise LifecycleFailure(f"service binary not found/executable: {service}")
        if not (bin_dir / "setting.ini").is_file():
            raise LifecycleFailure("setting.ini is missing next to the service")
        qt_root = runtime / "Qt" / "6.6.3" / "gcc_64"
        qmake = qt_root / "bin" / "qmake"
        qt_version = run_command([str(qmake), "-query", "QT_VERSION"], env=env).stdout.strip()
        if qt_version != "6.6.3":
            raise LifecycleFailure(f"expected Qt 6.6.3, got {qt_version!r}")
        result["build"] = {
            "service": str(service),
            "service_sha256": sha256_file(service),
            "qt_version": qt_version,
            "source_commit": result["source_commit"],
            "run_dir": str(runtime),
        }
        record(
            result,
            "preflight",
            {
                "service_exists": True,
                "service_sha256": result["build"]["service_sha256"],
                "qt_version": qt_version,
                "cwd": str(bin_dir),
            },
        )
        record(
            result,
            "network_namespace",
            {
                "host_netns": args.host_netns,
                "inside_netns": inside_ns,
                "different": inside_ns != args.host_netns,
                "interfaces": interfaces,
                "ip_brief": run_command(["ip", "-brief", "addr"], env=env).stdout.strip().splitlines(),
            },
        )

        first, first_handle, first_log = start_service(bin_dir, run_logs_dir, "first", env)
        procs.append((first, first_handle))
        result["logs"]["first_stdout"] = str(first_log)
        try:
            ready_seconds = wait_port(GRPC_PORT, time.monotonic() + args.timeout)
            if first.poll() is not None:
                raise LifecycleFailure(f"first instance exited early with {first.returncode}")
            time.sleep(0.5)
            pids = service_pids(inside_ns)
            if pids != [first.pid]:
                raise LifecycleFailure(f"expected exactly first pid {first.pid}, got {pids}")
            ss_listen = run_command(["ss", "-lntup"], env=env).stdout
            if f":{GRPC_PORT}" not in ss_listen:
                raise LifecycleFailure(f"gRPC port {GRPC_PORT} not in ss output")
            if f":{TCP_PORT}" not in ss_listen:
                raise LifecycleFailure(f"device TCP port {TCP_PORT} not in ss output")
            log_dir = xdg_data / "PICOBusinessSuitData" / "log"
            log_deadline = time.monotonic() + 5
            log_files = sorted(log_dir.glob("*.txt")) if log_dir.is_dir() else []
            while not log_files and time.monotonic() < log_deadline:
                time.sleep(0.1)
                log_files = sorted(log_dir.glob("*.txt")) if log_dir.is_dir() else []
            if not log_files:
                raise LifecycleFailure("service log file was not created")
            service_log = log_files[-1]
            if service_log is not None:
                result["logs"]["service"] = str(service_log)
            log_tail = tail(service_log) if service_log is not None else []
            service_log_text = read_text(service_log, limit=20000) if service_log is not None else ""
            if "create grpc server" not in service_log_text or "127.0.0.1:60061" not in service_log_text:
                raise LifecycleFailure("service log does not contain the expected gRPC listen line")
            if "tcp server listen failed" in service_log_text:
                raise LifecycleFailure("service reported tcp server listen failure")
            if "local server listen error" in service_log_text:
                raise LifecycleFailure("QLocalServer listen failed; check TMPDIR socket path length")
            record(
                result,
                "first_readiness",
                {
                    "pid": first.pid,
                    "grpc_ready_seconds": round(ready_seconds, 3),
                    "grpc_port": GRPC_PORT,
                    "device_tcp_port": TCP_PORT,
                    "service_pids": pids,
                    "listening": ss_listen.strip().splitlines(),
                    "service_log": str(service_log) if service_log else None,
                    "service_log_tail": log_tail,
                    "tmpdir": str(short_tmpdir),
                    "tmpdir_mode": result["tmpdir"]["mode"],
                    "tmpdir_path_bytes": result["tmpdir"]["path_bytes"],
                    "qlocal_server_warning": None,
                    "lockfile_exists": (xdg_data / "PICOBusinessSuitData" / "lockfile").exists(),
                },
            )
        finally:
            first_handle.flush()

        duplicate, duplicate_handle, duplicate_log = start_service(bin_dir, run_logs_dir, "duplicate", env)
        procs.append((duplicate, duplicate_handle))
        result["logs"]["duplicate_stdout"] = str(duplicate_log)
        marker = "client has been activate!"
        marker_before = service_log_text.count(marker)
        duplicate_started = time.monotonic()
        try:
            duplicate_rc = duplicate.wait(timeout=args.duplicate_timeout)
        except subprocess.TimeoutExpired:
            duplicate.kill()
            duplicate.wait(timeout=5)
            raise LifecycleFailure("duplicate instance did not exit in time")
        finally:
            duplicate_handle.flush()
        duplicate_elapsed = time.monotonic() - duplicate_started
        time.sleep(0.3)
        if duplicate_rc != 0:
            raise LifecycleFailure(f"duplicate instance exited with {duplicate_rc}, expected 0")
        if first.poll() is not None:
            raise LifecycleFailure("first instance died while duplicate was starting")
        pids = service_pids(inside_ns)
        if pids != [first.pid]:
            raise LifecycleFailure(f"expected only first pid after duplicate, got {pids}")
        if not port_open(GRPC_PORT):
            raise LifecycleFailure("gRPC port closed after duplicate")
        service_log_text_after = read_text(service_log, limit=20000)
        marker_after = service_log_text_after.count(marker)
        if marker_after <= marker_before:
            raise LifecycleFailure("duplicate instance did not log the single-instance marker")
        record(
            result,
            "duplicate_instance",
            {
                "exit_code": duplicate_rc,
                "exit_seconds": round(duplicate_elapsed, 3),
                "first_pid": first.pid,
                "service_pids": pids,
                "grpc_port_open": True,
                "single_instance_log_marker": marker,
                "marker_count_before": marker_before,
                "marker_count_after": marker_after,
                "duplicate_log_tail": tail(duplicate_log),
                "ss_after_duplicate": run_command(["ss", "-lntup"], env=env).stdout.strip().splitlines(),
            },
        )

        first_rc = stop_process(first)
        first_handle.flush()
        if first.poll() is None:
            raise LifecycleFailure("first instance did not exit after SIGTERM")
        closed_seconds = wait_port_closed(GRPC_PORT, time.monotonic() + 10)
        pids = service_pids(inside_ns)
        if pids:
            raise LifecycleFailure(f"service processes remain after SIGTERM: {pids}")
        lockfile = xdg_data / "PICOBusinessSuitData" / "lockfile"
        try:
            lockfile_size = lockfile.stat().st_size if lockfile.exists() else None
        except OSError:
            lockfile_size = None
        record(
            result,
            "sigterm_port_release",
            {
                "returncode": first_rc,
                "port_closed_seconds": round(closed_seconds, 3),
                "service_pids_after": pids,
                "lockfile_exists_after": lockfile.exists(),
                "lockfile_size": lockfile_size,
                "note": "abrupt SIGTERM; graceful deinit is not claimed",
                "ss_after": run_command(["ss", "-lntup"], env=env).stdout.strip().splitlines(),
            },
        )

        lockfile_before_restart = lockfile.exists()
        restart, restart_handle, restart_log = start_service(bin_dir, run_logs_dir, "restart", env)
        procs.append((restart, restart_handle))
        result["logs"]["restart_stdout"] = str(restart_log)
        try:
            restart_ready = wait_port(GRPC_PORT, time.monotonic() + args.timeout)
            if restart.poll() is not None:
                raise LifecycleFailure(f"restart exited early with {restart.returncode}")
            time.sleep(0.5)
            pids = service_pids(inside_ns)
            if pids != [restart.pid]:
                raise LifecycleFailure(f"expected exactly restart pid {restart.pid}, got {pids}")
            record(
                result,
                "restart_after_stale_lock",
                {
                    "pid": restart.pid,
                    "ready_seconds": round(restart_ready, 3),
                    "service_pids": pids,
                    "grpc_port_open": True,
                    "lockfile_existed_before_restart": lockfile_before_restart,
                },
            )
        finally:
            restart_handle.flush()

        restart_rc = stop_process(restart)
        restart_handle.flush()
        if restart.poll() is None:
            raise LifecycleFailure("restart instance did not exit after SIGTERM")
        wait_port_closed(GRPC_PORT, time.monotonic() + 10)
        pids = service_pids(inside_ns)
        if pids:
            raise LifecycleFailure(f"service processes remain after final SIGTERM: {pids}")
        record(
            result,
            "final_stop",
            {
                "returncode": restart_rc,
                "grpc_port_closed": True,
                "service_pids_after": pids,
                "ss_after": run_command(["ss", "-lntup"], env=env).stdout.strip().splitlines(),
            },
        )

        result["service_logs"] = {
            "first": tail(first_log),
            "duplicate": tail(duplicate_log),
            "restart": tail(restart_log),
        }
        write_result("passed")
        print("PC_SERVICE_LIFECYCLE_PASS", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001 - result file must capture everything
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
        write_result("failed")
        print(f"PC_SERVICE_LIFECYCLE_FAIL: {result['error']}", flush=True)
        return 1
    finally:
        for proc, handle in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            finally:
                try:
                    handle.close()
                except OSError:
                    pass
        if short_tmpdir is not None:
            removed = remove_own_tmpdir(short_tmpdir)
            result.setdefault("tmpdir", {})["removed"] = removed
            try:
                data = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = None
            if data is not None:
                data.setdefault("tmpdir", {})["removed"] = removed
                try:
                    result_path.write_text(
                        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                    )
                except OSError:
                    pass


class OuterState:
    def __init__(self, runtime: Path, port: int, result_path: Path, inner_log: Path) -> None:
        self.runtime = runtime
        self.port = port
        self.result_path = result_path
        self.inner_log = inner_log
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {
            "status": "starting",
            "started_at": utc_now(),
            "finished_at": None,
            "port": port,
            "runtime": str(runtime),
            "inner_log": str(inner_log),
            "result_path": str(result_path),
            "error": None,
        }

    def update(self, **values: Any) -> None:
        with self.lock:
            self.state.update(values)
        self.persist()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            snapshot = dict(self.state)
            snapshot["result"] = self._result_summary()
        return snapshot

    def _result_summary(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {
            "status": data.get("status"),
            "started_at": data.get("started_at"),
            "finished_at": data.get("finished_at"),
            "checks": [{"name": c.get("name"), "ok": c.get("ok")} for c in data.get("checks", [])],
            "error": data.get("error"),
        }

    def persist(self) -> None:
        with self.lock:
            payload = dict(self.state)
        try:
            (self.result_path.parent / "outer-status.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError:
            pass


def make_handler(state: OuterState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "PcServiceCheck/1.0"

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/status", "/healthz"):
                self._send_json(200, state.snapshot())
            elif self.path == "/result":
                try:
                    body = state.result_path.read_bytes()
                except OSError:
                    self._send_json(503, {"status": "pending", "result_path": str(state.result_path)})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._send_json(404, {"error": "not found"})

        def do_HEAD(self) -> None:  # noqa: N802
            if self.path in ("/", "/status", "/healthz", "/result"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"HTTP {self.address_string()} {fmt % args}", flush=True)

    return Handler


def run_outer(args: argparse.Namespace) -> int:
    runtime = Path(args.runtime).resolve()
    if not runtime.is_dir():
        print(f"PC_SERVICE_CHECK_STARTUP_FAIL: runtime directory missing: {runtime}", flush=True)
        return 2
    logs_root = ensure_dir(runtime / "logs")
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"
    run_logs_dir = ensure_dir(logs_root / "runs" / run_id)
    result_path = run_logs_dir / "lifecycle-result.json"
    inner_log = run_logs_dir / "lifecycle-inner.log"
    bin_dir = runtime / "src" / "RoboticsService" / "bin"
    qt_root = runtime / "Qt" / "6.6.3" / "gcc_64"
    state = OuterState(runtime, args.port, result_path, inner_log)

    def fail_startup(message: str) -> int:
        state.update(status="failed", error=message, finished_at=utc_now())
        print(f"PC_SERVICE_CHECK_STARTUP_FAIL: {message}", flush=True)
        return 2

    if not (bin_dir / SERVICE_NAME).is_file():
        return fail_startup(f"service binary missing: {bin_dir / SERVICE_NAME}")
    if not (qt_root / "lib" / "libQt6Core.so.6").exists():
        return fail_startup(f"Qt runtime missing: {qt_root}")
    if shutil.which("unshare") is None or shutil.which("ip") is None:
        return fail_startup("unshare/ip not found")
    if not Path("/usr/bin/python3.12").is_file():
        return fail_startup("python3.12 not found")

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    except OSError as exc:
        return fail_startup(f"could not bind 127.0.0.1:{args.port}: {exc}")
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, name="status-http", daemon=True)
    server_thread.start()
    print(f"PC_SERVICE_CHECK_READY http://127.0.0.1:{args.port}/status", flush=True)
    print(f"PC_SERVICE_CHECK_RUN {run_id} {run_logs_dir}", flush=True)

    host_netns = netns_id()
    inner_cmd = [
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "--",
        "/usr/bin/python3.12",
        "-I",
        str(Path(__file__).resolve()),
        "--inside",
        "--runtime",
        str(runtime),
        "--run-id",
        run_id,
        "--host-netns",
        host_netns,
        "--timeout",
        str(args.timeout),
        "--duplicate-timeout",
        str(args.duplicate_timeout),
    ]
    inner_handle = inner_log.open("wb", buffering=0)
    try:
        inner = subprocess.Popen(
            inner_cmd,
            cwd=str(runtime),
            stdout=inner_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        inner_handle.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        return fail_startup(f"could not launch inner harness: {exc}")
    state.update(status="running", inner_pid=inner.pid, inner_started_at=utc_now())
    stop_event = threading.Event()

    def on_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    def monitor() -> None:
        try:
            rc = inner.wait(timeout=args.overall_timeout)
        except subprocess.TimeoutExpired:
            state.update(status="failed", error="overall timeout", finished_at=utc_now())
            try:
                os.killpg(inner.pid, signal.SIGTERM)
            except OSError:
                pass
            return
        finally:
            inner_handle.flush()
        if result_path.is_file():
            try:
                data = json.loads(result_path.read_text(encoding="utf-8"))
                status = data.get("status", "failed")
                error = data.get("error")
            except (OSError, json.JSONDecodeError) as exc:
                status, error = "failed", f"could not read result: {exc}"
        else:
            status, error = "failed", f"inner exited {rc} without result file"
        state.update(status=status, inner_returncode=rc, finished_at=utc_now(), error=error)
        print(f"PC_SERVICE_CHECK_RESULT {status} rc={rc}", flush=True)
        if args.exit_after_test:
            stop_event.set()

    monitor_thread = threading.Thread(target=monitor, name="inner-monitor", daemon=True)
    monitor_thread.start()

    try:
        while not stop_event.is_set():
            time.sleep(0.2)
            if monitor_thread.is_alive() is False and args.exit_after_test:
                break
    finally:
        if inner.poll() is None:
            try:
                os.killpg(inner.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                inner.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(inner.pid, signal.SIGKILL)
                except OSError:
                    pass
                inner.wait(timeout=5)
        inner_handle.flush()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        monitor_thread.join(timeout=5)
        inner_handle.close()
        state.update(status=state.snapshot()["status"], stopped_at=utc_now())
    return 0 if state.snapshot().get("status") == "passed" else 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Finite isolated lifecycle check for PC Service")
    parser.add_argument("--runtime", required=True, help="runtime directory containing src/, Qt/ and logs/")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="outer status HTTP port (loopback only)")
    parser.add_argument("--timeout", type=float, default=30.0, help="service readiness timeout seconds")
    parser.add_argument("--duplicate-timeout", type=float, default=15.0, help="duplicate exit timeout seconds")
    parser.add_argument("--overall-timeout", type=float, default=120.0, help="inner harness overall timeout seconds")
    parser.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--host-netns", default="", help=argparse.SUPPRESS)
    parser.add_argument("--exit-after-test", action="store_true", help="stop the status server after the test")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.inside:
        return run_inner(args)
    return run_outer(args)


if __name__ == "__main__":
    raise SystemExit(main())
