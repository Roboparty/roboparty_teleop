"""Configuration defaults and validation for the remote ROS 2 recording client."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any


RECORDING_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "task": "",
    "start_service": "/recording/start",
    "stop_service": "/recording/stop",
    "status_topic": "/recording/status",
    "status_timeout_s": 3.0,
    "request_timeout_s": 45.0,
}


def validate_recording(raw: Any) -> dict[str, Any]:
    """Validate and normalize an optional top-level ``recording:`` YAML block."""

    if raw is not None and not isinstance(raw, Mapping):
        raise ValueError("recording must be a mapping")
    values = dict(raw or {})
    defaults = dict(RECORDING_DEFAULTS)
    unknown = set(values) - set(defaults)
    if unknown:
        raise ValueError(f"Unsupported recording options: {sorted(unknown)}")
    defaults.update(values)

    if type(defaults["enabled"]) is not bool:
        raise ValueError("recording.enabled must be true or false")

    for key in ("task", "start_service", "stop_service", "status_topic"):
        if not isinstance(defaults[key], str):
            raise ValueError(f"recording.{key} must be a string")
        if key != "task" and (not defaults[key].startswith("/") or len(defaults[key].strip()) <= 1):
            raise ValueError(f"recording.{key} must be an absolute ROS name")

    for key in ("status_timeout_s", "request_timeout_s"):
        raw_value = defaults[key]
        if isinstance(raw_value, bool):
            raise ValueError(f"recording.{key} must be finite and positive")
        try:
            value = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"recording.{key} must be finite and positive") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"recording.{key} must be finite and positive")
        defaults[key] = value

    return defaults
