"""Transport-independent sink contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import Generic, TypeVar


PayloadT = TypeVar("PayloadT")


class SinkError(RuntimeError):
    """Raised when a sink cannot be opened or publish a payload."""


class SinkState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"


class Sink(ABC, Generic[PayloadT]):
    """Small lifecycle contract shared by output transports.

    The payload type is deliberately generic. Transport-specific adapters
    should not own upstream schema validation or IK logic.
    """

    def __init__(self) -> None:
        self._state = SinkState.CLOSED

    @property
    def state(self) -> SinkState:
        return self._state

    def open(self) -> None:
        if self._state is SinkState.OPEN:
            return
        self._open()
        self._state = SinkState.OPEN

    @abstractmethod
    def _open(self) -> None:
        """Allocate/connect transport resources."""

    def publish(self, payload: PayloadT) -> None:
        if self._state is not SinkState.OPEN:
            raise SinkError("sink is closed; call open() before publish()")
        self._publish(payload)

    @abstractmethod
    def _publish(self, payload: PayloadT) -> None:
        """Write one payload to the transport."""

    def close(self) -> None:
        if self._state is SinkState.CLOSED:
            return
        self._close()
        self._state = SinkState.CLOSED

    def _close(self) -> None:
        """Release resources; subclasses may override."""

    def __enter__(self) -> "Sink[PayloadT]":
        self.open()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
