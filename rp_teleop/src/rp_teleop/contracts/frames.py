"""Immutable per-channel input and result envelopes; clocks are never mixed."""

from dataclasses import dataclass
import math

from .targets import BodyPoints, BodyTarget, HandTarget, finite_tuple

CHANNELS = ("body", "left", "right")
HAND_POINT_NAMES = ("wrist", "thumb", "index", "middle", "ring", "pinky")
# Metres in the side-specific RPHand wrist frame, wrist at the origin.
HAND_POINTS_SIZE = len(HAND_POINT_NAMES) * 3
BODY_NAMES = (
    "Pelvis", "Left_Hip", "Right_Hip", "Spine1", "Left_Knee", "Right_Knee",
    "Spine2", "Left_Ankle", "Right_Ankle", "Spine3", "Left_Foot", "Right_Foot",
    "Neck", "Left_Collar", "Right_Collar", "Head", "Left_Shoulder", "Right_Shoulder",
    "Left_Elbow", "Right_Elbow", "Left_Wrist", "Right_Wrist", "Left_Hand", "Right_Hand",
)

# PN-Link exposes a different 21-joint body.  Keep its topology explicit at
# the source boundary; the PN adapter constructs calibrated robot frames
# without passing through PICO/xrobot preprocessing.
PN_BODY_NAMES = (
    "Hips", "RightUpLeg", "RightLeg", "RightFoot", "LeftUpLeg", "LeftLeg",
    "LeftFoot", "Spine", "Spine1", "Spine2", "Neck", "Neck1", "Head",
    "RightShoulder", "RightArm", "RightForeArm", "RightHand",
    "LeftShoulder", "LeftArm", "LeftForeArm", "LeftHand",
)
PN_BODY_PARENTS = {
    "Hips": None, "RightUpLeg": "Hips", "RightLeg": "RightUpLeg",
    "RightFoot": "RightLeg", "LeftUpLeg": "Hips", "LeftLeg": "LeftUpLeg",
    "LeftFoot": "LeftLeg", "Spine": "Hips", "Spine1": "Spine",
    "Spine2": "Spine1", "Neck": "Spine2", "Neck1": "Neck", "Head": "Neck1",
    "RightShoulder": "Spine2", "RightArm": "RightShoulder",
    "RightForeArm": "RightArm", "RightHand": "RightForeArm",
    "LeftShoulder": "Spine2", "LeftArm": "LeftShoulder",
    "LeftForeArm": "LeftArm", "LeftHand": "LeftForeArm",
}
BODY_SIZES = {len(BODY_NAMES) * 7, len(PN_BODY_NAMES) * 7}


@dataclass(frozen=True)
class CapturedHand:
    """Preview only: wrist-local on SourceFrame, conditioned world on PreparedBody."""

    side: str
    points: BodyPoints
    generation: int
    received_ns: int

    def __post_init__(self):
        if self.side not in ("left", "right") or min(self.generation, self.received_ns) < 0:
            raise ValueError("Invalid hand preview metadata")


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
    hands: tuple[CapturedHand, ...] = ()

    def __post_init__(self):
        if self.channel not in CHANNELS or min(self.sequence, self.generation, self.received_ns, self.source_ns) < 0:
            raise ValueError("Invalid channel or frame metadata")
        if not self.valid:
            object.__setattr__(self, "values", ())
            object.__setattr__(self, "hands", ())
        elif self.channel == "body":
            values = tuple(float(value) for value in self.values)
            if len(values) not in BODY_SIZES or not all(math.isfinite(v) for v in values):
                raise ValueError(f"input must contain {sorted(BODY_SIZES)} values")
            object.__setattr__(self, "values", values)
        elif self.channel in ("left", "right"):
            values = tuple(float(value) for value in self.values)
            if len(values) not in (2, HAND_POINTS_SIZE) or not all(math.isfinite(v) for v in values):
                raise ValueError(f"input must contain 2 or {HAND_POINTS_SIZE} values")
            object.__setattr__(self, "values", values)
        else:
            raise ValueError("Invalid input channel")
        hands = tuple(self.hands)
        if hands and (self.channel != "body" or len({hand.side for hand in hands}) != len(hands)):
            raise ValueError("Hand previews require a body frame and unique sides")
        object.__setattr__(self, "hands", hands)


@dataclass(frozen=True)
class PreparedBody:
    """One conditioned human frame shared by live diagnostics and retargeting."""

    frame: SourceFrame
    points: BodyPoints
    orientations: tuple[tuple[float, ...], ...]
    root_name: str = "Pelvis"
    source_kind: str = "pico"
    parents: tuple[str | None, ...] = ()
    hands: tuple[CapturedHand, ...] = ()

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


PN_COMMANDS = frozenset(("N", "F", "C", "R"))


@dataclass(frozen=True)
class ControlEvent:
    action: str
    source: str
    sequence: int
    created_ns: int

    def __post_init__(self):
        if (self.action not in {"A", "X", "E", "STOP", "HELP",
                               "RECORD_START", "RECORD_STOP", *PN_COMMANDS}
                or min(self.sequence, self.created_ns) < 0):
            raise ValueError("Invalid control event")
