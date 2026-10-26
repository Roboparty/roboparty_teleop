"""Single-owner human conditioning before the display/solver fan-out."""

from dataclasses import replace
import time

from ..contracts.frames import BODY_NAMES, PN_BODY_NAMES, PN_BODY_PARENTS, PreparedBody
from ..contracts.targets import BodyPoints
from .body_alignment import LiveBodyAligner


class BodyInput:
    """Source-owned preprocessing with separate raw and prepared latest slots."""

    def __init__(self, raw, prepared, config, timeout_ns, *, source_kind="pico", pn_config=None):
        self.raw, self.prepared = raw, prepared
        self.preprocessor = HumanPreprocessor(config, source_kind=source_kind, pn_config=pn_config)
        self.timeout_ns = timeout_ns

    def put(self, frame):
        prepared = None
        try:
            if 0 <= time.monotonic_ns()-frame.received_ns <= self.timeout_ns:
                prepared = self.preprocessor.process(frame)
        except (ValueError, TypeError) as exc:
            frame = replace(frame, valid=False, values=(), reason=f"Human preprocessing: {exc}")
        if not self.raw.put(frame):
            return False
        return self.prepared.put(prepared)

    def get(self):
        return self.raw.get()


class HumanPreprocessor:
    def __init__(self, config, *, source_kind="pico", pn_config=None):
        self.config = config
        self.source_kind = str(source_kind).lower()
        self.pn_config = dict(pn_config or {})
        self._generation = None
        self._key = None
        self._latest = None
        self._aligner = None

    def process(self, frame):
        key = (frame.generation, frame.sequence)
        if key == self._key:
            return self._latest
        if not frame.valid:
            self._key, self._latest = key, None
            return None
        is_pn = len(frame.values) == len(PN_BODY_NAMES) * 7
        if self.source_kind in ("pn", "pnlink") and not is_pn:
            raise ValueError("PN body frame must contain the 21-joint payload")
        if self.source_kind == "pico" and is_pn:
            raise ValueError("PICO body frame cannot contain PN joints")
        names = PN_BODY_NAMES if is_pn else BODY_NAMES
        parents = PN_BODY_PARENTS if is_pn else {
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
        root_name = "Hips" if is_pn else "Pelvis"
        if frame.generation != self._generation:
            self._aligner = LiveBodyAligner(
                align_pelvis_xy_yaw=self.config.get("align_pelvis_xy_yaw", True),
                min_link_height_m=self.config.get("min_link_height_m", 0),
                height_strategy=self.config.get("height_strategy", "bootstrap"),
                bootstrap_frames=self.config.get("height_bootstrap_frames", 30),
                root_name=root_name,
            )
            self._generation = frame.generation
        poses = {name: (frame.values[i:i+3], frame.values[i+3:i+7])
                 for name, i in zip(names, range(0, len(frame.values), 7))}
        aligned = self._aligner.process(poses).poses
        points = BodyPoints(tuple(names), tuple(tuple(aligned[name][0]) for name in names),
                            tuple(parents[name] for name in names), root_name)
        orientations = tuple(tuple(float(v) for v in aligned[name][1]) for name in names)
        self._latest = PreparedBody(frame, points, orientations, root_name,
                                    "pn" if is_pn else "pico",
                                    tuple(parents[name] for name in names))
        self._key = key
        return self._latest
