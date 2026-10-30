"""Resolve resource paths relative to their owning configuration file."""

from dataclasses import dataclass
from pathlib import Path
import math

import yaml

from .contracts.targets import BodyTarget, HandTarget, finite_tuple


def _document(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}")
    return data


def _resource(owner: Path, value: str) -> Path:
    path = (owner.parent / Path(value).expanduser()).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    return path


@dataclass(frozen=True)
class HandMount:
    parent_link: str
    xyz: tuple[float, ...]
    rpy: tuple[float, ...]


@dataclass(frozen=True)
class PreviewConfig:
    body_urdf: Path
    hand_urdfs: dict[str, Path]
    mounts: dict[str, HandMount]
    stand: BodyTarget
    hand_joint_names: tuple[str, ...]
    counts_range: tuple[float, ...]
    hand_presets: dict[str, HandTarget]
    host: str
    port: int
    render_hz: float
    show_human: bool = True
    show_scaled: bool = False
    show_robot_fk: bool = False
    display_mode: str = "centered"
    comparison_spacing_m: float = 1.3
    robot_opacity: float = 0.45
    overlay_alignment: str = "xy"
    show_human_hands: bool = True
    hand_model_profile: Path | None = None

    @classmethod
    def load(cls, path: str | Path) -> "PreviewConfig":
        path = Path(path).expanduser().resolve()
        session = _document(path)
        robot_path = _resource(path, session["robot"])
        hands_path = _resource(path, session["hands"])
        robot, hands = _document(robot_path), _document(hands_path)
        viewer = session.get("visualization", {})
        names = tuple(hands["joint_names"])
        if len(names) != 6 or len(set(names)) != 6:
            raise ValueError("Exactly six unique hand joint names are required")
        counts_range = finite_tuple(hands["counts_range"], 2, "counts_range")
        if counts_range[0] >= counts_range[1]:
            raise ValueError("counts_range must be increasing")
        presets = {name: HandTarget(values) for name, values in hands["presets"].items()}
        if "open" not in presets:
            raise ValueError("An open hand preset is required")
        for preset in presets.values():
            if any(v < counts_range[0] or v > counts_range[1] for v in preset.counts):
                raise ValueError("Hand preset outside counts_range")
        rate, port = float(viewer.get("render_hz", 30)), int(viewer.get("port", 8080))
        if not math.isfinite(rate) or not 0 < rate <= 120 or not 1 <= port <= 65535:
            raise ValueError("render_hz must be in (0, 120] and port in [1, 65535]")
        layers = viewer.get("layers", {})
        if not isinstance(layers, dict) or set(layers) - {"human", "human_hands", "scaled", "robot_fk"}:
            raise ValueError("Visualization layers must be human/human_hands/scaled/robot_fk")
        if any(not isinstance(value, bool) for value in layers.values()):
            raise ValueError("Visualization layer values must be boolean")
        spacing = float(viewer.get("comparison_spacing_m", 1.3))
        if not math.isfinite(spacing) or not 0 <= spacing <= 5:
            raise ValueError("comparison_spacing_m must be in [0, 5]")
        display_mode = viewer.get("display_mode", "centered")
        if display_mode not in ("overlay", "centered", "world"):
            raise ValueError("display_mode must be overlay, centered or world")
        opacity = float(viewer.get("robot_opacity", 0.45))
        if not math.isfinite(opacity) or not 0.1 <= opacity <= 1:
            raise ValueError("robot_opacity must be in [0.1, 1]")
        alignment = viewer.get("overlay_alignment", "xy")
        if alignment not in ("xy", "xyz"):
            raise ValueError("overlay_alignment must be xy or xyz")
        mounts = {}
        for side in ("left", "right"):
            mount = robot["hand_mounts"][side]
            mounts[side] = HandMount(
                mount["parent_link"], finite_tuple(mount["xyz"], 3, "mount xyz"),
                finite_tuple(mount["rpy"], 3, "mount rpy"),
            )
        return cls(
            _resource(robot_path, robot["urdf"]),
            {side: _resource(hands_path, hands["urdf"][side]) for side in mounts},
            mounts,
            BodyTarget(tuple(robot["stand"]), tuple(robot["stand"].values()),
                       robot["root_position"], robot["root_wxyz"]),
            names, counts_range, presets, str(viewer.get("host", "127.0.0.1")), port, rate,
            layers.get("human", True), layers.get("scaled", False), layers.get("robot_fk", False),
            display_mode, spacing, opacity, alignment, layers.get("human_hands", True),
            hands_path if "kinematics" in hands else None,
        )
