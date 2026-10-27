"""URDF kinematics and six-channel display mapping, without a web server."""

from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import trimesh.transformations as transforms
from yourdfpy import URDF

from ..config import PreviewConfig
from ..contracts.targets import TargetSnapshot


def load_urdf(path: Path, *, load_meshes: bool = True) -> URDF:
    def resolve(fname: str) -> str:
        filename = fname
        if filename.startswith("package://"):
            # The imported description keeps its package layout (urdf/, meshes/).
            relative = filename[len("package://"):].partition("/")[2]
            target = path.parent.parent / relative
        else:
            target = path.parent / filename
        if not target.is_file():
            raise FileNotFoundError(f"Missing mesh in {path}: {target}")
        return str(target.resolve())

    for mesh in ET.parse(path).getroot().findall(".//mesh"):
        resolve(mesh.attrib["filename"])
    return URDF.load(path, filename_handler=resolve, load_meshes=load_meshes,
                     build_collision_scene_graph=False, load_collision_meshes=False)


class RobotModel:
    def __init__(self, config: PreviewConfig, *, load_meshes: bool = True):
        self.config = config
        self.body = load_urdf(config.body_urdf, load_meshes=load_meshes)
        self.hands = {side: load_urdf(path, load_meshes=load_meshes)
                      for side, path in config.hand_urdfs.items()}
        if set(self.body.actuated_joint_names) != set(config.stand.joint_names):
            raise ValueError("Stand target must name every actuated body joint exactly once")
        self.body_limits = {
            j.name: (j.limit.lower, j.limit.upper) for j in self.body.actuated_joints
        }
        self.hand_limits = {}
        self.mount_transforms = {}
        for side, hand in self.hands.items():
            if set(hand.actuated_joint_names) != set(config.hand_joint_names):
                raise ValueError(f"{side} hand joint layout does not match configuration")
            self.hand_limits[side] = np.array([
                (hand.joint_map[name].limit.lower, hand.joint_map[name].limit.upper)
                for name in config.hand_joint_names
            ])
            mount = config.mounts[side]
            if mount.parent_link not in self.body.link_map:
                raise ValueError(f"Missing wrist link: {mount.parent_link}")
            matrix = transforms.euler_matrix(*mount.rpy)
            matrix[:3, 3] = mount.xyz
            self.mount_transforms[side] = matrix

    def hand_angles(self, side: str, counts) -> dict[str, float]:
        values = np.asarray(counts, dtype=float)
        low, high = self.config.counts_range
        if values.shape != (6,) or not np.isfinite(values).all() or np.any((values < low) | (values > high)):
            raise ValueError("Hand counts are outside the configured display range")
        limits = self.hand_limits[side]
        angles = limits[:, 0] + (values - low) / (high - low) * (limits[:, 1] - limits[:, 0])
        return dict(zip(self.config.hand_joint_names, angles))

    def configurations(self, snapshot: TargetSnapshot) -> tuple[dict, dict]:
        body = dict(zip(snapshot.body.joint_names, snapshot.body.positions))
        if set(body) != set(self.body.actuated_joint_names):
            raise ValueError("Body target does not match the configured joint layout")
        for name, value in body.items():
            low, high = self.body_limits[name]
            # IK can land a few floating-point ulps beyond an active limit.
            # Preserve the target pose, allowing only a microradian of slack.
            if not low - 1e-6 <= value <= high + 1e-6:
                raise ValueError(f"Body joint {name}={value} outside [{low}, {high}]")
        hands = {side: self.hand_angles(side, getattr(snapshot, f"{side}_hand").counts)
                 for side in self.hands}
        return body, hands

    def update(self, snapshot: TargetSnapshot) -> None:
        body, hands = self.configurations(snapshot)
        self.body.update_cfg(body)
        for side, values in hands.items():
            self.hands[side].update_cfg(values)

    def hand_transform(self, side: str) -> np.ndarray:
        """Hand base in body-root coordinates; world root is applied by the scene."""
        return self.body.get_transform(self.config.mounts[side].parent_link) @ self.mount_transforms[side]
