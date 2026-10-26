"""Single-owner human conditioning before the display/solver fan-out."""

from dataclasses import replace
import time

from ..contracts.frames import BODY_NAMES, PreparedBody
from ..contracts.targets import BodyPoints
from .body_alignment import LiveBodyAligner


class BodyInput:
    """Source-owned preprocessing with separate raw and prepared latest slots."""

    def __init__(self, raw, prepared, config, timeout_ns):
        self.raw, self.prepared = raw, prepared
        self.preprocessor = HumanPreprocessor(config)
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
    def __init__(self, config):
        self.config = config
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
        if frame.generation != self._generation:
            self._aligner = LiveBodyAligner(
                align_pelvis_xy_yaw=self.config.get("align_pelvis_xy_yaw", True),
                min_link_height_m=self.config.get("min_link_height_m", 0),
                height_strategy=self.config.get("height_strategy", "bootstrap"),
                bootstrap_frames=self.config.get("height_bootstrap_frames", 30),
            )
            self._generation = frame.generation
        poses = {name: (frame.values[i:i+3], frame.values[i+3:i+7])
                 for name, i in zip(BODY_NAMES, range(0, len(frame.values), 7))}
        aligned = self._aligner.process(poses).poses
        points = BodyPoints(BODY_NAMES, tuple(tuple(aligned[name][0]) for name in BODY_NAMES))
        orientations = tuple(tuple(float(v) for v in aligned[name][1]) for name in BODY_NAMES)
        self._latest = PreparedBody(frame, points, orientations)
        self._key = key
        return self._latest
