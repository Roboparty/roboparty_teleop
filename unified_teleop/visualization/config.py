"""Configuration contract for the optional robot visualization process."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any, Mapping

from ..paths import resolve_config_environment


VISUALIZATION_LAYER_KEYS = frozenset(
    {
        "normalized_body",
        "pico_body",
        "scaled_body",
        "robot_reference",
        "pico_hands",
        "pico_controllers",
    }
)


@dataclass(frozen=True, slots=True)
class VisualizationLayers:
    normalized_body: bool = True
    scaled_body: bool = True
    robot_reference: bool = True
    pico_hands: bool = True
    pico_controllers: bool = False

    @property
    def pico_body(self) -> bool:
        return self.normalized_body

    def any_pico(self) -> bool:
        return bool(self.normalized_body or self.pico_hands or self.pico_controllers)

    def needs_retarget_capture(self) -> bool:
        return bool(self.scaled_body or self.robot_reference)


TELEOP_LAYER_DEFAULTS = VisualizationLayers(
    normalized_body=True,
    scaled_body=False,
    robot_reference=False,
    pico_hands=True,
    pico_controllers=False,
)


def visualization_layers_from_mapping(
    raw: Mapping[str, Any] | None,
    *,
    defaults: VisualizationLayers | None = None,
) -> VisualizationLayers:
    """Parse teleop or robot YAML layers. ``pico_body`` aliases ``normalized_body``.

    Robot YAML keeps all-on defaults. Teleop YAML should pass
    ``defaults=TELEOP_LAYER_DEFAULTS`` so omitted retarget layers stay off.
    """

    base = defaults or VisualizationLayers()
    data = {
        "normalized_body": base.normalized_body,
        "scaled_body": base.scaled_body,
        "robot_reference": base.robot_reference,
        "pico_hands": base.pico_hands,
        "pico_controllers": base.pico_controllers,
    }
    incoming = dict(raw or {})
    unknown = set(incoming) - VISUALIZATION_LAYER_KEYS
    if unknown:
        raise ValueError(f"unsupported visualization layers: {sorted(unknown)}")
    if "pico_body" in incoming:
        pico_body = bool(incoming.pop("pico_body"))
        if "normalized_body" in incoming and bool(incoming["normalized_body"]) != pico_body:
            raise ValueError("pico_body and normalized_body must agree")
        incoming["normalized_body"] = pico_body
    data.update({key: bool(value) for key, value in incoming.items()})
    return VisualizationLayers(**data)


@dataclass(frozen=True, slots=True)
class GMRHealthConfig:
    """Thresholds used by the viewer's local retarget stream monitor."""

    delayed_after_ms: float = 100.0
    stale_after_ms: float = 200.0
    rate_window_s: float = 1.0

    def __post_init__(self) -> None:
        delayed = float(self.delayed_after_ms)
        stale = float(self.stale_after_ms)
        window = float(self.rate_window_s)
        if delayed <= 0:
            raise ValueError("GMR health delayed_after_ms must be positive")
        if stale <= delayed:
            raise ValueError("GMR health stale_after_ms must exceed delayed_after_ms")
        if window <= 0:
            raise ValueError("GMR health rate_window_s must be positive")
        object.__setattr__(self, "delayed_after_ms", delayed)
        object.__setattr__(self, "stale_after_ms", stale)
        object.__setattr__(self, "rate_window_s", window)


@dataclass(frozen=True, slots=True)
class PicoVisualizationConfig:
    """Viewer settings for Pico-only scenes that do not load MJCF."""

    name: str = "pico"
    layers: VisualizationLayers = field(
        default_factory=lambda: VisualizationLayers(
            normalized_body=True,
            scaled_body=False,
            robot_reference=False,
            pico_hands=True,
            pico_controllers=True,
        )
    )
    port: int | None = 8080
    gmr_health: GMRHealthConfig = field(default_factory=GMRHealthConfig)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("visualization name cannot be empty")
        if self.port is not None and not 0 <= int(self.port) <= 65535:
            raise ValueError("visualization port must be in [0, 65535]")


@dataclass(frozen=True, slots=True)
class RobotVisualizationConfig:
    name: str
    mjcf_path: Path
    joint_names: tuple[str, ...]
    body_names: tuple[str, ...]
    tracked_body_name: str | None = None
    layers: VisualizationLayers = field(default_factory=VisualizationLayers)
    gmr_health: GMRHealthConfig = field(default_factory=GMRHealthConfig)
    port: int | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("visualization robot name cannot be empty")
        object.__setattr__(self, "mjcf_path", Path(self.mjcf_path).expanduser().resolve())
        for field_name in ("joint_names", "body_names"):
            names = tuple(str(name) for name in getattr(self, field_name))
            if not names or any(not name for name in names):
                raise ValueError(f"{field_name} must contain non-empty names")
            if len(set(names)) != len(names):
                raise ValueError(f"{field_name} contains duplicates")
            object.__setattr__(self, field_name, names)
        if self.tracked_body_name is not None and self.tracked_body_name not in self.body_names:
            raise ValueError("tracked_body_name must appear in body_names")
        if self.port is not None and not 0 <= int(self.port) <= 65535:
            raise ValueError("visualization port must be in [0, 65535]")


def load_robot_visualization_config(path: str | Path) -> RobotVisualizationConfig:
    """Load a robot viewer YAML; relative MJCF paths are relative to the YAML."""

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - project requires PyYAML
        raise RuntimeError("PyYAML is required to load visualization config") from exc

    source = Path(path).expanduser().resolve()
    with source.open("r", encoding="utf-8") as stream:
        data: Any = yaml.safe_load(stream)
    if not isinstance(data, Mapping):
        raise ValueError("robot visualization config must be a YAML mapping")
    variable_pattern = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
    environ = resolve_config_environment()

    def expand_environment(value: Any) -> Any:
        if isinstance(value, str):
            names = variable_pattern.findall(value)
            missing = [name for name in names if name not in environ]
            if missing:
                raise ValueError(
                    "undefined environment variable(s) in robot visualization config: "
                    + ", ".join(missing)
                )
            for name in names:
                value = value.replace(f"${{{name}}}", environ[name])
            return os.path.expandvars(os.path.expanduser(value))
        if isinstance(value, list):
            return [expand_environment(item) for item in value]
        if isinstance(value, Mapping):
            return {key: expand_environment(item) for key, item in value.items()}
        return value

    data = expand_environment(data)
    values = dict(data.get("robot", data))
    required = {"name", "mjcf_path", "joint_names", "body_names"}
    missing = sorted(required - values.keys())
    if missing:
        raise ValueError(f"robot visualization config is missing {missing}")

    mjcf_path = Path(str(values.pop("mjcf_path"))).expanduser()
    if not mjcf_path.is_absolute():
        mjcf_path = source.parent / mjcf_path
    layers_raw = values.pop("layers", {}) or {}
    if not isinstance(layers_raw, Mapping):
        raise ValueError("visualization layers must be a mapping")
    try:
        layers = visualization_layers_from_mapping(layers_raw)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    health_raw = values.pop("gmr_health", {}) or {}
    if not isinstance(health_raw, Mapping):
        raise ValueError("visualization gmr_health must be a mapping")
    allowed_health = {"delayed_after_ms", "stale_after_ms", "rate_window_s"}
    unknown_health = set(health_raw) - allowed_health
    if unknown_health:
        raise ValueError(
            f"unsupported visualization gmr_health options: {sorted(unknown_health)}"
        )
    gmr_health = GMRHealthConfig(**dict(health_raw))
    allowed = {
        "name", "joint_names", "body_names", "tracked_body_name", "port"
    }
    unknown = set(values) - allowed
    if unknown:
        raise ValueError(f"unsupported robot visualization options: {sorted(unknown)}")
    return RobotVisualizationConfig(
        mjcf_path=mjcf_path, layers=layers, gmr_health=gmr_health, **values
    )
