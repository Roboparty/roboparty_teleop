"""Execution lanes for in-process, spawned, and external-Python workers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import importlib
import multiprocessing as mp
from multiprocessing import spawn as mp_spawn
from multiprocessing.reduction import DupFd
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Callable, Iterator, Literal, Mapping, Sequence

import numpy as np

from .binary_ipc import (
    BinaryIPCClosedError,
    BinaryIPCError,
    BinaryPipeEndpoint,
    DEFAULT_MAX_PAYLOAD_BYTES,
    FLAG_NONE,
    FLAG_RESET,
    MSG_ERROR,
    MSG_FRAME,
    MSG_PING,
    MSG_READY,
    MSG_RESULT,
    MSG_SHUTDOWN,
)
from .hhtools_client import hhtools_worker_env

ExecutionMode = Literal["inproc", "spawn", "external_python"]

LaneHandler = Callable[
    [dict[str, np.ndarray], dict[str, Any], bool],
    tuple[Mapping[str, np.ndarray], Mapping[str, Any]] | Mapping[str, np.ndarray],
]


class LaneError(RuntimeError):
    """Base error for execution lanes."""


class LaneClosedError(LaneError):
    """Raised when a lane is closed or its worker process exited unexpectedly."""


class LaneTimeoutError(LaneError):
    """Raised when a lane startup or call exceeds its timeout."""


class LaneRemoteError(LaneError):
    """Raised when a worker reports an exception."""


@dataclass(frozen=True, slots=True)
class LaneResult:
    """Result produced by an execution lane for a submitted frame."""

    seq: int
    timestamp_ns: int
    arrays: dict[str, np.ndarray]
    meta: dict[str, Any]


def _normalize_handler_output(
    output: Any,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    if isinstance(output, tuple) and len(output) == 2:
        raw_arrays, raw_meta = output
        return dict(raw_arrays or {}), dict(raw_meta or {})
    if isinstance(output, Mapping):
        return dict(output), {}
    raise TypeError(
        "lane handler must return a dict of arrays or a (arrays, meta) tuple"
    )


def _close_handler(handler: Any) -> None:
    closer = getattr(handler, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:
            pass


def run_binary_worker_loop(
    handler: LaneHandler,
    read_fd: int,
    write_fd: int,
    ready_meta: Mapping[str, Any] | None = None,
    *,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
) -> None:
    """Event-driven binary IPC worker loop shared by SpawnLane and ExternalPythonLane.

    Blocks on ``select.select`` with zero polling sleep and drains bursts to
    the latest ``MSG_FRAME`` before invoking ``handler``.
    """
    endpoint = BinaryPipeEndpoint(
        read_fd,
        write_fd,
        max_payload_bytes=max_payload_bytes,
        close_fds=False,
    )
    try:
        endpoint.send(
            MSG_READY,
            seq=0,
            timestamp_ns=time.monotonic_ns(),
            arrays={},
            meta=dict(ready_meta or {}),
        )
        while True:
            try:
                msg = endpoint.recv_latest(timeout_s=None)
            except BinaryIPCClosedError:
                break
            if msg is None:
                continue
            if msg.msg_type == MSG_SHUTDOWN:
                break
            if msg.msg_type == MSG_PING:
                try:
                    endpoint.send(
                        MSG_PING,
                        seq=msg.seq,
                        timestamp_ns=time.monotonic_ns(),
                        arrays={},
                        meta=msg.meta,
                    )
                except BinaryIPCClosedError:
                    break
                continue
            if msg.msg_type != MSG_FRAME:
                continue
            reset = bool(msg.flags & FLAG_RESET)
            try:
                out_arrays, out_meta = _normalize_handler_output(
                    handler(msg.arrays, msg.meta, reset)
                )
            except Exception as exc:
                try:
                    endpoint.send(
                        MSG_ERROR,
                        seq=msg.seq,
                        timestamp_ns=time.monotonic_ns(),
                        arrays={},
                        meta={
                            "error": str(exc),
                            "type": type(exc).__name__,
                            "traceback": traceback.format_exc(),
                        },
                    )
                except BinaryIPCClosedError:
                    break
                continue
            try:
                endpoint.send(
                    MSG_RESULT,
                    seq=msg.seq,
                    timestamp_ns=time.monotonic_ns(),
                    arrays=out_arrays,
                    meta=out_meta,
                )
            except BinaryIPCClosedError:
                break
    finally:
        endpoint.close()
        _close_handler(handler)


def _root_depth(path: str, roots: Sequence[str]) -> int:
    """Length of the longest root that contains ``path``, or -1."""

    return max(
        (len(root) for root in roots if path == root or path.startswith(root + os.sep)),
        default=-1,
    )


def without_ros_paths(paths: Sequence[str], *, python: str | None = None) -> list[str]:
    """Drop the entries that a sourced ROS environment added to a search path.

    ROS ships its own Pinocchio, built for NumPy 1. A solver that finds it
    before the one in its own environment fails to start. ``python`` is the
    interpreter that will use the path, by default the running one. Its own
    entries stay, because a conda ROS lives inside the interpreter's prefix.
    """

    ros_roots = ["/opt/ros"]
    for name in ("AMENT_PREFIX_PATH", "COLCON_PREFIX_PATH"):
        ros_roots += [item.rstrip("/") for item in os.environ.get(name, "").split(":")]
    ros_roots = [root for root in ros_roots if root]
    if python is None:
        own_roots = [sys.prefix, sys.base_prefix]
    else:
        executable = Path(shutil.which(python) or python).absolute()
        own_roots = [str(executable.parent.parent), str(executable.resolve().parent.parent)]
    own_roots = [root.rstrip("/") for root in own_roots]
    # The most specific root decides: the prefix of /bin/python3 is "/", which
    # contains every ROS path without owning any of them.
    return [
        path
        for path in paths
        if _root_depth(path, own_roots) >= _root_depth(path, ros_roots)
    ]


def ros_free_search_path(name: str, *, python: str | None = None) -> str | None:
    """A path variable without its ROS entries, or ``None`` if nothing is left."""

    entries = [item for item in os.environ.get(name, "").split(":") if item]
    return ":".join(without_ros_paths(entries, python=python)) or None


def _set_environment(values: Mapping[str, str | None]) -> None:
    for name, value in values.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


@contextmanager
def _ros_free_spawn() -> Iterator[None]:
    """Let a process spawned inside this block start without ROS paths.

    Cleaning up in the child is too late: the loader has read LD_LIBRARY_PATH,
    and multiprocessing has imported this package from the parent's sys.path.
    The parent's own sys.path stays as it is, because other threads may be
    importing ROS modules.
    """

    names = ("LD_LIBRARY_PATH", "PYTHONPATH")
    previous = {name: os.environ.get(name) for name in names}
    get_preparation_data = mp_spawn.get_preparation_data

    def ros_free_preparation_data(name: str) -> dict[str, Any]:
        data = get_preparation_data(name)
        data["sys_path"] = without_ros_paths(data["sys_path"])
        return data

    try:
        _set_environment({name: ros_free_search_path(name) for name in names})
        mp_spawn.get_preparation_data = ros_free_preparation_data
        yield
    finally:
        mp_spawn.get_preparation_data = get_preparation_data
        _set_environment(previous)


def _import_factory(factory_path: str) -> Callable[..., LaneHandler]:
    if ":" not in factory_path:
        raise ValueError(
            f"worker_factory_path must be 'module.path:callable', got {factory_path!r}"
        )
    module_name, attr_path = factory_path.split(":", 1)
    obj: Any = importlib.import_module(module_name)
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"worker factory {factory_path!r} is not callable")
    return obj


def _spawn_worker_entry(
    read_dup: DupFd,
    write_dup: DupFd,
    worker_factory_path: str,
    worker_kwargs: dict[str, Any],
    max_payload_bytes: int,
) -> None:
    """Entrypoint executed in the spawned child process."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    read_fd = read_dup.detach()
    write_fd = write_dup.detach()
    try:
        try:
            factory = _import_factory(worker_factory_path)
            handler = factory(**worker_kwargs)
        except Exception as exc:
            endpoint = BinaryPipeEndpoint(
                read_fd,
                write_fd,
                max_payload_bytes=max_payload_bytes,
                close_fds=False,
            )
            try:
                endpoint.send(
                    MSG_ERROR,
                    seq=0,
                    timestamp_ns=time.monotonic_ns(),
                    arrays={},
                    meta={
                        "stage": "startup",
                        "error": str(exc),
                        "type": type(exc).__name__,
                        "traceback": traceback.format_exc(),
                    },
                )
            except BinaryIPCError:
                pass
            finally:
                endpoint.close()
            return
        run_binary_worker_loop(
            handler,
            read_fd,
            write_fd,
            ready_meta={"pid": os.getpid(), "factory": worker_factory_path},
            max_payload_bytes=max_payload_bytes,
        )
    finally:
        for fd in (read_fd, write_fd):
            try:
                os.close(fd)
            except OSError:
                pass


class ExecutionLane(ABC):
    """Abstract execution lane for retargeting or compute workers."""

    @property
    @abstractmethod
    def mode(self) -> ExecutionMode:
        """Execution mode identifier."""

    @property
    @abstractmethod
    def is_alive(self) -> bool:
        """Whether the lane is started and able to process requests."""

    @abstractmethod
    def start(self) -> None:
        """Start the underlying worker (idempotent if already alive)."""

    @abstractmethod
    def submit(
        self,
        seq: int,
        timestamp_ns: int,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
    ) -> None:
        """Submit a frame for execution."""

    @abstractmethod
    def poll_result(self, timeout_s: float = 0.0) -> LaneResult | None:
        """Poll for the latest completed result, waiting up to ``timeout_s``."""

    @abstractmethod
    def call(
        self,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
        timeout_s: float | None = None,
    ) -> LaneResult:
        """Synchronously submit a frame and wait for its result."""

    @abstractmethod
    def close(self) -> None:
        """Shut down the lane and release its resources."""

    def __enter__(self) -> ExecutionLane:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class InprocLane(ExecutionLane):
    """Zero-copy in-process execution lane."""

    def __init__(self, handler: LaneHandler) -> None:
        self._handler = handler
        self._started = False
        self._closed = False
        self._seq = 0
        self._latest_result: LaneResult | None = None
        self._lock = threading.RLock()

    @property
    def mode(self) -> ExecutionMode:
        return "inproc"

    @property
    def is_alive(self) -> bool:
        return self._started and not self._closed

    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise LaneClosedError("InprocLane has been closed")
            self._started = True

    def submit(
        self,
        seq: int,
        timestamp_ns: int,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
    ) -> None:
        with self._lock:
            if not self.is_alive:
                raise LaneClosedError("InprocLane is not started or is closed")
            self._seq = max(self._seq, int(seq))
            out_arrays, out_meta = _normalize_handler_output(
                self._handler(dict(arrays), dict(meta or {}), bool(reset))
            )
            self._latest_result = LaneResult(
                seq=int(seq),
                timestamp_ns=time.monotonic_ns(),
                arrays=out_arrays,
                meta=out_meta,
            )

    def poll_result(self, timeout_s: float = 0.0) -> LaneResult | None:
        del timeout_s
        with self._lock:
            if not self.is_alive and self._latest_result is None:
                return None
            result = self._latest_result
            self._latest_result = None
            return result

    def call(
        self,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
        timeout_s: float | None = None,
    ) -> LaneResult:
        del timeout_s
        with self._lock:
            if not self.is_alive:
                raise LaneClosedError("InprocLane is not started or is closed")
            self._seq += 1
            seq = self._seq
            self.submit(seq, time.monotonic_ns(), arrays, meta=meta, reset=reset)
            result = self._latest_result
            self._latest_result = None
            assert result is not None
            return result

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._started = False
            self._latest_result = None
            _close_handler(self._handler)


class _BinaryIPCLane(ExecutionLane):
    """Shared binary-IPC transport logic for out-of-process lanes."""

    def __init__(
        self,
        *,
        startup_timeout_s: float,
        call_timeout_s: float,
        max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    ) -> None:
        if startup_timeout_s <= 0 or call_timeout_s <= 0:
            raise ValueError("startup_timeout_s and call_timeout_s must be positive")
        self.startup_timeout_s = float(startup_timeout_s)
        self.call_timeout_s = float(call_timeout_s)
        self.max_payload_bytes = int(max_payload_bytes)
        self._endpoint: BinaryPipeEndpoint | None = None
        self._ready_meta: dict[str, Any] = {}
        self._seq = 0

    @property
    def ready_meta(self) -> dict[str, Any]:
        return dict(self._ready_meta)

    def _diagnostic_suffix(self) -> str:
        return ""

    def _wait_ready(self) -> None:
        endpoint = self._endpoint
        if endpoint is None:
            raise LaneClosedError(f"{type(self).__name__} endpoint is not initialized")
        try:
            msg = endpoint.recv(timeout_s=self.startup_timeout_s)
        except BinaryIPCClosedError as exc:
            raise LaneClosedError(
                f"{type(self).__name__} exited before ready{self._diagnostic_suffix()}"
            ) from exc
        if msg is None:
            raise LaneTimeoutError(
                f"{type(self).__name__} did not report ready within "
                f"{self.startup_timeout_s:.2f}s{self._diagnostic_suffix()}"
            )
        if msg.msg_type == MSG_ERROR:
            detail = msg.meta.get("error", "worker startup failed")
            raise LaneRemoteError(
                f"{type(self).__name__} startup error: {detail}{self._diagnostic_suffix()}"
            )
        if msg.msg_type != MSG_READY:
            raise LaneError(
                f"{type(self).__name__} unexpected startup message type: {msg.msg_type}"
            )
        self._ready_meta = dict(msg.meta)

    def submit(
        self,
        seq: int,
        timestamp_ns: int,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
    ) -> None:
        endpoint = self._endpoint
        if endpoint is None or not self.is_alive:
            raise LaneClosedError(
                f"{type(self).__name__} is not alive{self._diagnostic_suffix()}"
            )
        self._seq = max(self._seq, int(seq))
        flags = FLAG_RESET if reset else FLAG_NONE
        try:
            endpoint.send(
                MSG_FRAME,
                seq=int(seq),
                timestamp_ns=int(timestamp_ns),
                arrays=arrays,
                meta=meta,
                flags=flags,
            )
        except BinaryIPCClosedError as exc:
            raise LaneClosedError(
                f"{type(self).__name__} closed during submit{self._diagnostic_suffix()}"
            ) from exc

    def poll_result(self, timeout_s: float = 0.0) -> LaneResult | None:
        endpoint = self._endpoint
        if endpoint is None:
            raise LaneClosedError(f"{type(self).__name__} is not started")
        try:
            msg = endpoint.recv_latest(timeout_s=timeout_s)
        except BinaryIPCClosedError as exc:
            raise LaneClosedError(
                f"{type(self).__name__} closed while polling{self._diagnostic_suffix()}"
            ) from exc
        if msg is None:
            return None
        if msg.msg_type == MSG_ERROR:
            detail = msg.meta.get("error", "remote worker error")
            raise LaneRemoteError(
                f"{type(self).__name__} remote error (seq={msg.seq}): {detail}"
            )
        if msg.msg_type == MSG_SHUTDOWN:
            raise LaneClosedError(f"{type(self).__name__} received shutdown")
        if msg.msg_type != MSG_RESULT:
            return None
        return LaneResult(
            seq=msg.seq,
            timestamp_ns=msg.timestamp_ns,
            arrays=msg.arrays,
            meta=msg.meta,
        )

    def call(
        self,
        arrays: Mapping[str, np.ndarray],
        meta: Mapping[str, Any] | None = None,
        reset: bool = False,
        timeout_s: float | None = None,
    ) -> LaneResult:
        effective_timeout = (
            self.call_timeout_s if timeout_s is None else float(timeout_s)
        )
        self._seq += 1
        target_seq = self._seq
        self.submit(
            target_seq,
            time.monotonic_ns(),
            arrays,
            meta=meta,
            reset=reset,
        )
        deadline = time.monotonic() + max(0.0, effective_timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise LaneTimeoutError(
                    f"{type(self).__name__} call timed out after "
                    f"{effective_timeout:.3f}s (seq={target_seq}){self._diagnostic_suffix()}"
                )
            result = self.poll_result(timeout_s=remaining)
            if result is None:
                if time.monotonic() >= deadline:
                    raise LaneTimeoutError(
                        f"{type(self).__name__} call timed out after "
                        f"{effective_timeout:.3f}s (seq={target_seq}){self._diagnostic_suffix()}"
                    )
                continue
            if result.seq >= target_seq:
                return result

    def _send_shutdown_best_effort(self) -> None:
        endpoint = self._endpoint
        if endpoint is None or endpoint.closed:
            return
        try:
            endpoint.send(
                MSG_SHUTDOWN,
                seq=0,
                timestamp_ns=time.monotonic_ns(),
                timeout_s=0.05,
            )
        except (BinaryIPCError, OSError, TimeoutError):
            pass


class SpawnLane(_BinaryIPCLane):
    """Out-of-process lane using ``multiprocessing.get_context('spawn')`` + OS pipes."""

    def __init__(
        self,
        worker_factory_path: str,
        worker_kwargs: Mapping[str, Any] | None = None,
        *,
        startup_timeout_s: float = 30.0,
        call_timeout_s: float = 1.0,
        max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
        isolate_from_ros: bool = False,
    ) -> None:
        super().__init__(
            startup_timeout_s=startup_timeout_s,
            call_timeout_s=call_timeout_s,
            max_payload_bytes=max_payload_bytes,
        )
        self.isolate_from_ros = bool(isolate_from_ros)
        self.worker_factory_path = str(worker_factory_path)
        self.worker_kwargs = dict(worker_kwargs or {})
        self._process: Any | None = None

    @property
    def mode(self) -> ExecutionMode:
        return "spawn"

    @property
    def is_alive(self) -> bool:
        return (
            self._process is not None
            and self._process.is_alive()
            and self._endpoint is not None
            and not self._endpoint.closed
            and not self._endpoint.eof
        )

    def start(self) -> None:
        if self.is_alive:
            return
        if self._process is not None or self._endpoint is not None:
            self.close()
        ctx = mp.get_context("spawn")
        p2c_r, p2c_w = os.pipe()
        try:
            c2p_r, c2p_w = os.pipe()
        except Exception:
            for fd in (p2c_r, p2c_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise
        proc = None
        try:
            proc = ctx.Process(
                target=_spawn_worker_entry,
                args=(
                    DupFd(p2c_r),
                    DupFd(c2p_w),
                    self.worker_factory_path,
                    self.worker_kwargs,
                    self.max_payload_bytes,
                ),
                daemon=True,
            )
            with _ros_free_spawn() if self.isolate_from_ros else nullcontext():
                proc.start()
        except Exception:
            for fd in (p2c_r, p2c_w, c2p_r, c2p_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise

        # Close child ends in parent so child exit surfaces immediately as EOF.
        for fd in (p2c_r, c2p_w):
            try:
                os.close(fd)
            except OSError:
                pass

        self._process = proc
        try:
            self._endpoint = BinaryPipeEndpoint(
                c2p_r,
                p2c_w,
                max_payload_bytes=self.max_payload_bytes,
                close_fds=True,
            )
        except Exception:
            for fd in (c2p_r, p2c_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            self.close()
            raise
        try:
            self._wait_ready()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._send_shutdown_best_effort()
        if self._endpoint is not None:
            self._endpoint.close()
            self._endpoint = None
        proc = self._process
        self._process = None
        if proc is not None:
            proc.join(timeout=2.0)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=1.0)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=1.0)
            if not proc.is_alive():
                try:
                    proc.close()
                except ValueError:
                    pass


class ExternalPythonLane(_BinaryIPCLane):
    """Out-of-process lane running an external Python interpreter over binary stdio."""

    def __init__(
        self,
        python: str | Path,
        worker_script: str | Path,
        worker_args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
        *,
        startup_timeout_s: float = 30.0,
        call_timeout_s: float = 1.0,
        max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    ) -> None:
        super().__init__(
            startup_timeout_s=startup_timeout_s,
            call_timeout_s=call_timeout_s,
            max_payload_bytes=max_payload_bytes,
        )
        self.python = str(Path(python).expanduser())
        self.worker_script = str(Path(worker_script).expanduser())
        self.worker_args = tuple(str(arg) for arg in worker_args)
        self._env_override = None if env is None else dict(env)
        self._process: subprocess.Popen[bytes] | None = None
        self._stderr_lines: deque[str] = deque(maxlen=50)
        self._stderr_thread: threading.Thread | None = None

    @property
    def mode(self) -> ExecutionMode:
        return "external_python"

    @property
    def is_alive(self) -> bool:
        return (
            self._process is not None
            and self._process.poll() is None
            and self._endpoint is not None
            and not self._endpoint.closed
            and not self._endpoint.eof
        )

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._stderr_lines)

    def _diagnostic_suffix(self) -> str:
        tail = list(self._stderr_lines)[-5:]
        if not tail:
            return ""
        return " | stderr: " + " ; ".join(tail)

    def _drain_stderr(self, stream: Any) -> None:
        try:
            for raw_line in stream:
                line = raw_line.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._stderr_lines.append(line)
        except Exception:
            pass

    def start(self) -> None:
        if self.is_alive:
            return
        if self._process is not None or self._endpoint is not None:
            self.close()
        python = self.python
        if not Path(python).is_file():
            resolved = shutil.which(python)
            if resolved is None:
                raise FileNotFoundError(f"external python interpreter not found: {self.python}")
            python = resolved
        if not Path(self.worker_script).is_file():
            raise FileNotFoundError(f"external worker script not found: {self.worker_script}")

        clean_env = hhtools_worker_env(self._env_override)
        self._stderr_lines.clear()
        proc = subprocess.Popen(
            [python, "-E", "-u", self.worker_script, *self.worker_args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=clean_env,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        self._process = proc
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            args=(proc.stderr,),
            name="external-lane-stderr",
            daemon=True,
        )
        self._stderr_thread.start()
        self._endpoint = BinaryPipeEndpoint(
            proc.stdout.fileno(),
            proc.stdin.fileno(),
            max_payload_bytes=self.max_payload_bytes,
            close_fds=False,
        )
        try:
            self._wait_ready()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._send_shutdown_best_effort()
        if self._endpoint is not None:
            self._endpoint.close()
            self._endpoint = None
        proc = self._process
        self._process = None
        thread = self._stderr_thread
        self._stderr_thread = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        try:
                            proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            pass
            finally:
                if thread is not None and thread.is_alive():
                    thread.join(timeout=0.5)
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
        elif thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
