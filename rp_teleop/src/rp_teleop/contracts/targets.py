"""Display targets. All angles are radians; root position is in metres."""

from dataclasses import dataclass
import math


def finite_tuple(values, size: int, name: str) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if len(result) != size or not all(math.isfinite(value) for value in result):
        raise ValueError(f"{name} must contain {size} finite values")
    return result


@dataclass(frozen=True)
class BodyTarget:
    joint_names: tuple[str, ...]
    positions: tuple[float, ...]
    root_position: tuple[float, ...] = (0.0, 0.0, 0.0)
    root_wxyz: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0)

    def __post_init__(self):
        names = tuple(self.joint_names)
        if not names or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
            raise ValueError("joint_names must be nonempty and unique")
        object.__setattr__(self, "joint_names", names)
        object.__setattr__(self, "positions", finite_tuple(self.positions, len(names), "positions"))
        object.__setattr__(self, "root_position", finite_tuple(self.root_position, 3, "root_position"))
        quat = finite_tuple(self.root_wxyz, 4, "root_wxyz")
        norm = math.hypot(*quat)
        if norm < 1e-8:
            raise ValueError("root_wxyz must be nonzero")
        object.__setattr__(self, "root_wxyz", tuple(v / norm for v in quat))


@dataclass(frozen=True)
class HandTarget:
    counts: tuple[float, ...]

    def __post_init__(self):
        object.__setattr__(self, "counts", finite_tuple(self.counts, 6, "hand counts"))


@dataclass(frozen=True)
class TargetSnapshot:
    body: BodyTarget
    left_hand: HandTarget
    right_hand: HandTarget
    sequence: int
    created_monotonic_ns: int

    def __post_init__(self):
        if not isinstance(self.body, BodyTarget) or not all(
            isinstance(hand, HandTarget) for hand in (self.left_hand, self.right_hand)
        ):
            raise TypeError("snapshot requires body and both hand targets")
        if self.sequence < 0 or self.created_monotonic_ns < 0:
            raise ValueError("sequence and monotonic time must be nonnegative")
