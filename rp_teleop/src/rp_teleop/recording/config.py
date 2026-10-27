"""Configuration for the RP1 capture_recorder ROS interface."""

import math


def recording_settings(document):
    defaults = dict(enabled=False, task="teleop", start_service="/recording/start",
                    stop_service="/recording/stop", status_topic="/recording/status",
                    status_timeout_s=3.0, request_timeout_s=45.0)
    if not isinstance(document, dict) or set(document) - defaults.keys():
        raise ValueError("Invalid recording configuration")
    values = {**defaults, **document}
    if not isinstance(values["enabled"], bool):
        raise ValueError("recording.enabled must be boolean")
    for name in ("task", "start_service", "stop_service", "status_topic"):
        if not isinstance(values[name], str) or (name != "task" and not values[name].startswith("/")):
            raise ValueError(f"Invalid recording.{name}")
    for name in ("status_timeout_s", "request_timeout_s"):
        values[name] = float(values[name])
        if not math.isfinite(values[name]) or values[name] <= 0:
            raise ValueError(f"recording.{name} must be finite and positive")
    return values
