"""Canonical /pico/* topic names shared by teleop config and the ROS sidecar."""

from __future__ import annotations

from typing import Any, Mapping


TOPICS = {
    "body_poses": "/pico/body/poses",
    "hand_left_poses": "/pico/hand/left/poses",
    "hand_right_poses": "/pico/hand/right/poses",
    "hand_left_active": "/pico/hand/left/active",
    "hand_right_active": "/pico/hand/right/active",
    "controller_left_pose": "/pico/controller/left/pose",
    "controller_right_pose": "/pico/controller/right/pose",
    "controller_left_joy": "/pico/controller/left/joy",
    "controller_right_joy": "/pico/controller/right/joy",
}


def resolve_topic_names(overrides: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Merge YAML/CLI topic overrides onto the default /pico/* names."""

    resolved = dict(TOPICS)
    raw = dict(overrides or {})
    unknown = set(raw) - set(TOPICS)
    if unknown:
        raise ValueError(f"unsupported pico topic names: {sorted(unknown)}")
    for key, value in raw.items():
        name = str(value).strip()
        if not name.startswith("/"):
            raise ValueError(f"pico topic {key!r} must be an absolute ROS name")
        resolved[key] = name
    return resolved
