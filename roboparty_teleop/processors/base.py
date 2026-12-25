"""Processor contracts for converting XR frames into robot references."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol


@dataclass(slots=True)
class RobotReference:
    """Normalized robot target shared by GMR, IK, and output sinks.

    Arrays are intentionally typed as ``Any`` here so the core package does not
    require NumPy at import time. Concrete processors may return NumPy arrays.

    ``human_pose`` holds the operator's own joints (``joint_names``,
    ``position`` in metres, ``orientation`` wxyz, ``frame_id``). It is not scaled
    to the robot; the ``skeleton`` option may have brought it to a standard size.
    A reference may carry only this.
    """

    sequence_id: int
    source_timestamp_ns: int
    processor: str
    joint_position: Any | None = None
    root_position: Any | None = None
    root_orientation: Any | None = None
    body_position: Any | None = None
    body_orientation: Any | None = None
    velocity: Any | None = None
    effort: Any | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    human_pose: Mapping[str, Any] | None = None


class ProcessorFrameError(RuntimeError):
    """Identify the stage of a recoverable per-frame processor failure."""

    def __init__(self, processor: str, stage: str, cause: Exception) -> None:
        self.processor = str(processor)
        self.stage = str(stage)
        self.cause = cause
        super().__init__(
            f"{self.processor} {self.stage} failed: "
            f"{type(cause).__name__}: {cause}"
        )


class TeleopProcessor(Protocol):
    name: str
    required_components: frozenset[str]

    def process(self, frame: Any) -> RobotReference:
        """Convert one validated TeleopFrame into a robot reference."""


def require_components(frame: Any, required: frozenset[str], processor: str) -> None:
    available = getattr(frame, "available_components", frozenset())
    missing = sorted(required - set(available))
    if missing:
        raise ValueError(
            f"{processor} requires components {missing}; "
            f"available={sorted(available)}"
        )
