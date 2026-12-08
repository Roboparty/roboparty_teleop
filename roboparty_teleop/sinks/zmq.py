"""Optional ZeroMQ output sink."""

from __future__ import annotations

import json
from typing import Any, Callable, Generic, TypeVar

from .base import Sink, SinkError

PayloadT = TypeVar("PayloadT")


class ZmqSink(Sink[PayloadT], Generic[PayloadT]):
    """Publish JSON payloads over a ZeroMQ PUB socket.

    Importing this module does not require ``pyzmq``. The dependency is
    imported only when ``open`` is called, which keeps optional transports from
    breaking unrelated deployments and unit tests.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        topic: str = "",
        context: Any = None,
        socket_type: int | None = None,
        encoder: Callable[[PayloadT], str | bytes] | None = None,
        bind: bool = False,
        latest_only: bool = True,
    ) -> None:
        super().__init__()
        self.endpoint = endpoint
        self.topic = topic
        self._context = context
        self._socket_type = socket_type
        self._encoder = encoder or self._encode_json
        self.bind = bind
        self.latest_only = latest_only
        self._socket: Any = None

    @staticmethod
    def _encode_json(payload: Any) -> str:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    def _open(self) -> None:
        zmq = None
        if self._context is None or self._socket_type is None:
            try:
                import zmq
            except ImportError as exc:
                raise SinkError("ZmqSink requires the optional 'pyzmq' package") from exc

        context = self._context if self._context is not None else zmq.Context.instance()
        socket_type = self._socket_type if self._socket_type is not None else zmq.PUB
        socket = context.socket(socket_type)
        try:
            if zmq is not None and hasattr(socket, "setsockopt"):
                socket.setsockopt(zmq.LINGER, 0)
                if self.latest_only:
                    socket.setsockopt(zmq.SNDHWM, 1)
                    socket.setsockopt(zmq.CONFLATE, 1)
            if self.bind:
                socket.bind(self.endpoint)
            else:
                socket.connect(self.endpoint)
        except Exception:
            socket.close(0)
            raise
        self._socket = socket

    def _publish(self, payload: PayloadT) -> None:
        if self._socket is None:
            raise SinkError("ZMQ socket is not open")
        data = self._encoder(payload)
        if isinstance(data, str):
            data = data.encode("utf-8")
        if self.topic:
            data = self.topic.encode("utf-8") + b" " + data
        self._socket.send(data)

    def _close(self) -> None:
        if self._socket is not None:
            self._socket.close(0)
            self._socket = None
