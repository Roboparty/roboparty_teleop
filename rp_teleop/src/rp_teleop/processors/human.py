"""Source-owned human preparation and shared wrist attachment for display/IK."""

from dataclasses import replace
import time

import numpy as np

from ..contracts.frames import BODY_NAMES, PN_BODY_NAMES, PN_BODY_PARENTS, PreparedBody
from ..contracts.targets import BodyPoints
from .body_alignment import LiveBodyAligner, _quat_normalize, _rotate

PICO_PARENTS = {
    "Pelvis": None, "Left_Hip": "Pelvis", "Right_Hip": "Pelvis", "Spine1": "Pelvis",
    "Left_Knee": "Left_Hip", "Right_Knee": "Right_Hip", "Spine2": "Spine1",
    "Left_Ankle": "Left_Knee", "Right_Ankle": "Right_Knee", "Spine3": "Spine2",
    "Left_Foot": "Left_Ankle", "Right_Foot": "Right_Ankle", "Neck": "Spine3",
    "Left_Collar": "Neck", "Right_Collar": "Neck", "Head": "Neck",
    "Left_Shoulder": "Left_Collar", "Right_Shoulder": "Right_Collar",
    "Left_Elbow": "Left_Shoulder", "Right_Elbow": "Right_Shoulder",
    "Left_Wrist": "Left_Elbow", "Right_Wrist": "Right_Elbow",
    "Left_Hand": "Left_Wrist", "Right_Hand": "Right_Wrist",
}


class BodyInput:
    def __init__(self, raw, prepared, config, timeout_ns, *, source_kind):
        self.raw, self.prepared = raw, prepared
        self.prepare = prepare_pn if source_kind in ("pn", "pnlink") else PicoHumanPreprocessor(config).process
        self.timeout_ns = timeout_ns

    def put(self, frame):
        prepared = None
        try:
            if frame.valid and 0 <= time.monotonic_ns()-frame.received_ns <= self.timeout_ns:
                prepared = self.prepare(frame)
        except (ValueError, TypeError) as exc:
            frame = replace(frame, valid=False, values=(), reason=f"Human preprocessing: {exc}")
        if not self.raw.put(frame):
            return False
        return self.prepared.put(prepared)

    def get(self):
        return self.raw.get()


def input_poses(frame, names):
    if len(frame.values) != len(names) * 7:
        raise ValueError(f"Body frame must contain {len(names)} joints")
    return {name: (np.asarray(frame.values[i:i+3]), np.asarray(frame.values[i+3:i+7]))
            for name, i in zip(names, range(0, len(frame.values), 7))}


def prepare_body(frame, poses, names, parents, root_name, source_kind):
    points = BodyPoints(names, tuple(tuple(poses[name][0]) for name in names),
                        tuple(parents[name] for name in names), root_name)
    orientations = tuple(tuple(poses[name][1]) for name in names)
    hands = []
    for hand in frame.hands:
        if hand.points.root_name not in poses:
            continue
        wrist, rotation = poses[hand.points.root_name]
        attached = replace(hand.points, positions=tuple(
            tuple(wrist + _rotate(rotation, np.asarray(point))) for point in hand.points.positions))
        hands.append(replace(hand, points=attached))
    return PreparedBody(frame, points, orientations, root_name, source_kind, points.parents, tuple(hands))


def prepare_pn(frame):
    if not frame.valid:
        return None
    poses = {name: (position, _quat_normalize(quaternion))
             for name, (position, quaternion) in input_poses(frame, PN_BODY_NAMES).items()}
    return prepare_body(frame, poses, PN_BODY_NAMES, PN_BODY_PARENTS, "Hips", "pn")


class PicoHumanPreprocessor:
    def __init__(self, config):
        self.config = config
        self._generation = self._key = self._latest = None

    def process(self, frame):
        key = (frame.generation, frame.sequence)
        if key == self._key:
            return self._latest
        if not frame.valid:
            self._key, self._latest = key, None
            return None
        poses = input_poses(frame, BODY_NAMES)
        if frame.generation != self._generation:
            self._aligner = LiveBodyAligner(
                align_pelvis_xy_yaw=self.config.get("align_pelvis_xy_yaw", True),
                min_link_height_m=self.config.get("min_link_height_m", 0),
                height_strategy=self.config.get("height_strategy", "bootstrap"),
                bootstrap_frames=self.config["height_bootstrap_frames"],
            )
            self._generation = frame.generation
        aligned = self._aligner.process(poses).poses
        self._latest = prepare_body(frame, aligned, BODY_NAMES, PICO_PARENTS, "Pelvis", "pico")
        self._key = key
        return self._latest
