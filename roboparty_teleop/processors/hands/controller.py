"""Legacy RPHand controller mapping, separate from display-only presets."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONTROLLER_CONFIG: dict[str, Any] = {
    "open": (0.8, 0.0, 0.0, 0.0, 0.0, 0.0),
    "grasp": (0.8, 1.0, 1.0, 1.0, 1.0, 1.0),
    "pinch": (0.8, 0.8, 0.8, 0.0, 0.0, 0.0),
    "deadzone": 0.05,
    "scale": 1.0,
}


def validate_controller_config(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a single-side controller preset mapping."""
    cfg = dict(DEFAULT_CONTROLLER_CONFIG)
    cfg.update(raw)
    result: dict[str, Any] = {}
    for preset in ("open", "grasp", "pinch"):
        values = cfg.get(preset)
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)) or len(values) != 6:
            raise ValueError(f"controller config {preset!r} must have 6 numeric values")
        parsed = tuple(float(v) for v in values)
        if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in parsed):
            raise ValueError(f"controller config {preset!r} values must be finite in [0, 1]")
        result[preset] = parsed
    deadzone = float(cfg["deadzone"])
    scale = float(cfg["scale"])
    if not math.isfinite(deadzone) or not 0.0 <= deadzone <= 1.0:
        raise ValueError("controller config deadzone must be finite in [0, 1]")
    if not math.isfinite(scale) or scale < 0.0:
        raise ValueError("controller config scale must be finite and non-negative")
    result["deadzone"] = deadzone
    result["scale"] = scale
    return result


def load_controller_config(
    config: str | Path | Mapping[str, Any] | None,
    *,
    side: str,
) -> dict[str, Any]:
    """Load and merge shared + side-specific controller config from YAML or mapping."""
    if side not in ("left", "right"):
        raise ValueError(f"side must be 'left' or 'right', got {side!r}")
    if config is None:
        return validate_controller_config({})
    if isinstance(config, (str, Path)):
        path = Path(config).expanduser().resolve()
        with path.open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
        if not isinstance(document, Mapping):
            raise ValueError(f"controller config in {path} must be a mapping")
    elif isinstance(config, Mapping):
        document = config
    else:
        raise TypeError("controller config must be a path or mapping")

    merged = {k: v for k, v in document.items() if k not in ("left", "right")}
    side_override = document.get(side)
    if side_override is not None:
        if not isinstance(side_override, Mapping):
            raise ValueError(f"controller config {side!r} override must be a mapping")
        merged.update(side_override)
    return validate_controller_config(merged)


def controller_target(values: tuple[float, float], config: Mapping[str, Any]) -> tuple[int, ...]:
    """Map controller ``(trigger, grip)`` to six RPHand motor counts in ``[0, 10000]``."""
    trigger_raw, grip_raw = values
    trigger = float(trigger_raw)
    grip = float(grip_raw)
    if not (math.isfinite(trigger) and math.isfinite(grip)):
        raise ValueError("controller trigger and grip must be finite")
    deadzone = float(config["deadzone"])
    scale = float(config["scale"])
    trigger = max(0.0, min(1.0, trigger))
    grip = max(0.0, min(1.0, grip))
    trigger = trigger * scale if trigger >= deadzone else 0.0
    grip = grip * scale if grip >= deadzone else 0.0
    counts: list[int] = []
    for o, g, p in zip(config["open"], config["grasp"], config["pinch"]):
        blended = max(o + trigger * (g - o), o + grip * (p - o))
        counts.append(max(0, min(10000, int(round(10000.0 * blended)))))
    return tuple(counts)
