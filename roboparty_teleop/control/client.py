"""Minimal synchronous client for the control API (tests, CLI, reference impl)."""

from __future__ import annotations

import json
from typing import Any
import uuid

from . import protocol as P


class ControlClient:
    """REQ client that recreates its socket after a timeout (REQ lockstep)."""

    def __init__(
        self,
        endpoint: str = P.DEFAULT_COMMAND_ENDPOINT,
        *,
        timeout_s: float = 2.0,
        boot_id: str | None = None,
    ) -> None:
        import zmq

        self.boot_id = boot_id
        self._zmq = zmq
        self.endpoint = str(endpoint)
        self.timeout_ms = int(timeout_s * 1000)
        self._context = zmq.Context.instance()
        self._socket: Any = None

    def _connect(self) -> Any:
        if self._socket is None:
            sock = self._context.socket(self._zmq.REQ)
            sock.setsockopt(self._zmq.LINGER, 0)
            sock.setsockopt(self._zmq.RCVTIMEO, self.timeout_ms)
            sock.setsockopt(self._zmq.SNDTIMEO, self.timeout_ms)
            sock.connect(self.endpoint)
            self._socket = sock
        return self._socket

    def call(self, cmd: str, args: dict[str, Any] | None = None, *, request_id: str | None = None) -> dict[str, Any]:
        request = {
            "v": P.PROTOCOL_VERSION,
            "id": request_id or uuid.uuid4().hex,
            "cmd": cmd,
            "args": dict(args or {}),
        }
        if self.boot_id is not None:
            request["boot_id"] = self.boot_id
        sock = self._connect()
        try:
            sock.send(json.dumps(request).encode("utf-8"))
            reply = json.loads(sock.recv().decode("utf-8"))
        except self._zmq.Again as exc:
            self.close()
            raise TimeoutError(f"control API did not reply to {cmd!r} within {self.timeout_ms} ms") from exc
        if reply.get("id") != request["id"]:
            self.close()
            raise RuntimeError("control API reply id mismatch")
        return reply

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close(0)
            self._socket = None

    def __enter__(self) -> "ControlClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
