"""Common source contracts.

The source layer deliberately keeps the SDK-specific payload opaque. Downstream
normalization can validate and map the payload to the project's canonical schema.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class SourceFrame:
    """One coherent input sample returned by a source.

    ``body`` and the optional device maps contain SDK-native values. The source
    does not silently change quaternion order or coordinate frames.
    """

    timestamp_ns: int
    body: Any = None
    controllers: Mapping[str, Any] = field(default_factory=dict)
    hands: Mapping[str, Any] = field(default_factory=dict)
    headset_pose: Any = None
    velocities: Any = None
    accelerations: Any = None
    imu_timestamps: Any = None
    motion_trackers: Any = None
    component_timestamps: Mapping[str, int] = field(default_factory=dict)
    # Native Body timestamp from the SDK payload. This must not be replaced by
    # the device-wide timestamp: head/controller packets can advance while the
    # Body cache remains frozen. Kept last to preserve positional compatibility.
    body_timestamp_ns: int = 0
    # Host monotonic time captured when this process observed the source frame.
    # It is used for deadlines and is never compared with device timestamps.
    received_monotonic_ns: int = 0
    # Host UNIX wall time after the polling Body read / at native callback entry,
    # for epoch timestamp diagnostics. Never use it for safety deadlines.
    received_wall_time_ns: int = 0


class Source(ABC):
    """Minimal pull-based source interface."""

    @abstractmethod
    def start(self) -> None:
        """Initialize the underlying device or SDK."""

    @abstractmethod
    def poll(self) -> SourceFrame | None:
        """Return the newest frame, or ``None`` when no frame is available."""

    @abstractmethod
    def close(self) -> None:
        """Release the underlying device or SDK."""

    def __enter__(self) -> "Source":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
