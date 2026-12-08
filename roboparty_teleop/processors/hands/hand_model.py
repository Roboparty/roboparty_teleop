"""Shared hand ranges and passive coupling, independent of the solver/viewer."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import yaml


@dataclass(frozen=True)
class JointCoupling:
    follower: str
    driver: str
    x: np.ndarray
    y: np.ndarray
    slopes: np.ndarray

    def evaluate(self, angle: float) -> tuple[float, float]:
        """Value and right-hand slope at knots; hold endpoints outside the table."""
        if angle < self.x[0]:
            return float(self.y[0]), 0.0
        if angle > self.x[-1]:
            return float(self.y[-1]), 0.0
        index = min(max(int(self.x.searchsorted(angle, side="right")) - 1, 0), len(self.slopes) - 1)
        slope = self.slopes[index]
        return float(self.y[index] + slope * (angle - self.x[index])), float(slope)


@dataclass(frozen=True)
class HandModelProfile:
    path: Path
    joint_names: tuple[str, ...]
    active_limits: np.ndarray
    couplings: tuple[JointCoupling, ...]

    @classmethod
    def load(cls, path: str | Path) -> HandModelProfile:
        path = Path(path).expanduser().resolve()
        with path.open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream)
        if not isinstance(document, dict) or not isinstance(document.get("kinematics"), dict):
            raise ValueError(f"Missing hand kinematics configuration in {path}")
        names = tuple(document.get("joint_names", ()))
        if len(names) != 6 or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != 6:
            raise ValueError("Hand profile requires six unique active joint names")
        config = document["kinematics"]
        if set(config) != {"active_limits_degrees", "coupling_table"}:
            raise ValueError("Hand kinematics requires active_limits_degrees and coupling_table")
        ranges = config["active_limits_degrees"]
        if not isinstance(ranges, dict) or set(ranges) != set(names):
            raise ValueError("Active limits must name exactly the six active joints")
        limits = np.radians(np.asarray([ranges[n] for n in names], dtype=float))
        if limits.shape != (6, 2) or not np.isfinite(limits).all() or np.any(limits[:, 0] >= limits[:, 1]):
            raise ValueError("Active limits must be finite increasing pairs")
        table_path = config["coupling_table"]
        if not isinstance(table_path, str) or not table_path.strip():
            raise ValueError("coupling_table must be a resource path")
        with (path.parent / table_path).open(encoding="utf-8") as stream:
            data = json.load(stream)
        if (
            data.get("version") != 1
            or data.get("interpolation") != "piecewise_linear"
            or data.get("outside_domain") != "hold_endpoint"
        ):
            raise ValueError("Unsupported hand coupling table format")
        tables = data.get("tables")
        if not isinstance(tables, dict) or len(tables) != 5:
            raise ValueError("Hand profile requires five passive joint tables")
        couplings, drivers = [], set()
        for follower, entry in tables.items():
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid passive table: {follower}")
            driver = entry.get("driver")
            if not follower or follower in names or driver not in names or driver in drivers:
                raise ValueError(f"Invalid passive joint dependency: {follower}")
            samples = np.radians(np.asarray(entry.get("samples_degrees"), dtype=float))
            if (
                samples.ndim != 2
                or samples.shape[1] != 2
                or len(samples) < 2
                or not np.isfinite(samples).all()
                or np.any(np.diff(samples[:, 0]) <= 0)
                or np.any(np.diff(samples[:, 1]) < 0)
            ):
                raise ValueError(f"Passive table must contain finite monotonic samples: {follower}")
            low, high = limits[names.index(driver)]
            if low < samples[0, 0] or high > samples[-1, 0]:
                raise ValueError(f"Active range exceeds coupling table domain: {driver}")
            x, y = samples[:, 0].copy(), samples[:, 1].copy()
            slopes = np.diff(y) / np.diff(x)
            if not np.isfinite(slopes).all():
                raise ValueError(f"Invalid coupling slopes: {follower}")
            for array in (x, y, slopes):
                array.setflags(write=False)
            couplings.append(JointCoupling(follower, driver, x, y, slopes))
            drivers.add(driver)
        limits.setflags(write=False)
        return cls(path, names, limits, tuple(couplings))

    @property
    def joint_limits(self) -> dict[str, tuple[float, float]]:
        limits = {n: tuple(pair) for n, pair in zip(self.joint_names, self.active_limits)}
        for curve in self.couplings:
            low, high = limits[curve.driver]
            limits[curve.follower] = (curve.evaluate(low)[0], curve.evaluate(high)[0])
        return limits

    def validate_urdf(self, path: str | Path) -> None:
        joints = {j.get("name"): j for j in ET.parse(path).getroot().findall("joint")}
        moving = {n for n, j in joints.items() if j.get("type") != "fixed"}
        if moving != set(self.joint_names) | {c.follower for c in self.couplings}:
            raise ValueError("Hand profile does not match the URDF moving joints")
        for name in moving:
            if joints[name].get("type") != "revolute":
                raise ValueError(f"Expected revolute hand joint: {name}")
        for name in self.joint_names:
            if joints[name].find("mimic") is not None:
                raise ValueError(f"Active joint cannot be a URDF mimic joint: {name}")
        for curve in self.couplings:
            mimic = joints[curve.follower].find("mimic")
            if mimic is None or mimic.get("joint") != curve.driver:
                raise ValueError(f"Hand profile disagrees with URDF dependency: {curve.follower}")

    def configuration(self, active: dict[str, float]) -> dict[str, float]:
        if set(active) != set(self.joint_names) or not np.isfinite(list(active.values())).all():
            raise ValueError("Expected six finite active hand angles")
        result = dict(active)
        for curve in self.couplings:
            result[curve.follower] = curve.evaluate(active[curve.driver])[0]
        return result
