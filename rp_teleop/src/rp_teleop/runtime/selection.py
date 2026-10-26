"""Time-based target transitions; no input acquisition or publishing."""

import math
from dataclasses import dataclass, replace

from ..contracts.targets import BodyPoints, BodyTarget, HandTarget


def yaw(quat):
    w, x, y, z = quat
    return math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z))


def yaw_quat(angle):
    return (math.cos(angle/2), 0.0, 0.0, math.sin(angle/2))


@dataclass(frozen=True)
class BodyAnchor:
    """Fixed XY/yaw mapping from a live source to the selected target frame."""

    source_xy: tuple[float, ...]
    target_xy: tuple[float, ...]
    angle: float

    @classmethod
    def between(cls, source, target):
        return cls(source.root_position[:2], target.root_position[:2],
                   yaw(target.root_wxyz)-yaw(source.root_wxyz))

    def point(self, position):
        x, y = position[0]-self.source_xy[0], position[1]-self.source_xy[1]
        c, s = math.cos(self.angle), math.sin(self.angle)
        return (self.target_xy[0]+c*x-s*y, self.target_xy[1]+s*x+c*y, position[2])

    def body(self, target):
        c, s = math.cos(self.angle/2), math.sin(self.angle/2)
        w, x, y, z = target.root_wxyz
        return replace(target, root_position=self.point(target.root_position),
                       root_wxyz=(c*w-s*z, c*x-s*y, c*y+s*x, c*z+s*w))

    def points(self, points):
        if points is None:
            return None
        return BodyPoints(points.names, tuple(self.point(p) for p in points.positions),
                          points.parents, points.root_name)


def stand_at(stand, current):
    return replace(stand, root_position=(*current.root_position[:2], stand.root_position[2]),
                   root_wxyz=yaw_quat(yaw(current.root_wxyz)))


def interpolate(start, end, alpha):
    def blend(a, b):
        return tuple(x + alpha * (y - x) for x, y in zip(a, b))

    if isinstance(end, HandTarget):
        return HandTarget(blend(start.counts, end.counts))
    a, b = start.root_wxyz, end.root_wxyz
    dot = sum(x * y for x, y in zip(a, b))
    if dot < 0:
        b, dot = tuple(-x for x in b), -dot
    if dot > 0.9995:
        quat = blend(a, b)
    else:
        theta = math.acos(min(1.0, dot))
        quat = tuple((math.sin((1-alpha)*theta)*x + math.sin(alpha*theta)*y) / math.sin(theta)
                     for x, y in zip(a, b))
    return BodyTarget(end.joint_names, blend(start.positions, end.positions),
                      blend(start.root_position, end.root_position), quat)


class TargetSelector:
    def __init__(self, initial, duration_ns):
        self.output = initial
        self.duration_ns = duration_ns
        self._key = None
        self._start = initial
        self._started_ns = 0

    def select(self, target, key, now_ns):
        if target is None:
            self._key = None
            return self.output
        if key != self._key:
            self._start, self._started_ns, self._key = self.output, now_ns, key
        alpha = 1.0 if not self.duration_ns else min(1.0, max(0.0, (now_ns-self._started_ns)/self.duration_ns))
        self.output = interpolate(self._start, target, alpha)
        return self.output
