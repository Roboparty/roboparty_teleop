"""Immutable per-channel input and result envelopes; clocks are never mixed."""

from dataclasses import dataclass

from .targets import BodyPoints, BodyTarget, HandTarget, finite_tuple

CHANNELS = ("body", "left", "right")
BODY_NAMES = (
    "Pelvis", "Left_Hip", "Right_Hip", "Spine1", "Left_Knee", "Right_Knee",
    "Spine2", "Left_Ankle", "Right_Ankle", "Spine3", "Left_Foot", "Right_Foot",
    "Neck", "Left_Collar", "Right_Collar", "Head", "Left_Shoulder", "Right_Shoulder",
    "Left_Elbow", "Right_Elbow", "Left_Wrist", "Right_Wrist", "Left_Hand", "Right_Hand",
)


@dataclass(frozen=True)
class SourceFrame:
    channel: str
    sequence: int
    generation: int
    received_ns: int
    source_ns: int
    values: tuple[float, ...]
    valid: bool = True
    reason: str = ""

    def __post_init__(self):
        if self.channel not in CHANNELS or min(self.sequence, self.generation, self.received_ns, self.source_ns) < 0:
            raise ValueError("Invalid channel or frame metadata")
        size = 168 if self.channel == "body" else 2
        object.__setattr__(self, "values", finite_tuple(self.values, size if self.valid else 0, "input"))


@dataclass(frozen=True)
class PreparedBody:
    """One conditioned human frame shared by live diagnostics and retargeting."""

    frame: SourceFrame
    points: BodyPoints
    orientations: tuple[tuple[float, ...], ...]
    root_name: str = "Pelvis"

    @property
    def root_position(self):
        return self.points.positions[self.points.names.index(self.root_name)]

    @property
    def root_wxyz(self):
        return self.orientations[self.points.names.index(self.root_name)]


@dataclass(frozen=True)
class TargetCandidate:
    frame: SourceFrame
    completed_ns: int
    target: BodyTarget | HandTarget | None
    error: str = ""
    scaled: BodyPoints | None = None
    # Robot body positions generated from the exact qpos in ``target``.
    robot_fk: BodyPoints | None = None
    # Aligned human positions consumed by the retargeter for body candidates.
    human: BodyPoints | None = None


@dataclass(frozen=True)
class ControlEvent:
    action: str
    source: str
    sequence: int
    created_ns: int

    def __post_init__(self):
        if self.action not in ("A", "X", "E", "STOP") or min(self.sequence, self.created_ns) < 0:
            raise ValueError("Invalid control event")
