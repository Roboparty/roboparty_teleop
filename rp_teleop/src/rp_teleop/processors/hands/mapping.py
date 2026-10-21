"""Map six RPHand joint angles to independently configurable motor counts."""

import numpy as np


class HandCountMapping:
    def __init__(self, limits, *, counts_min=(0,) * 6, counts_max=(10000,) * 6,
                 reverse=(False,) * 6):
        self.limits = np.asarray(limits, dtype=float)
        self.low = np.asarray(counts_min, dtype=float)
        self.high = np.asarray(counts_max, dtype=float)
        self.reverse = np.asarray(reverse)
        if (self.limits.shape != (6, 2) or not np.isfinite(self.limits).all()
                or np.any(self.limits[:, 0] >= self.limits[:, 1])):
            raise ValueError("expected six finite increasing joint limits")
        if (self.low.shape != (6,) or self.high.shape != (6,)
                or not np.isfinite(self.low).all() or not np.isfinite(self.high).all()
                or np.any(self.low < 0) or np.any(self.high > 10000)
                or np.any(self.low > self.high)
                or np.any(self.low != np.rint(self.low)) or np.any(self.high != np.rint(self.high))):
            raise ValueError("counts limits must be six integers with 0 <= min <= max <= 10000")
        if self.reverse.shape != (6,) or self.reverse.dtype != np.dtype(bool):
            raise ValueError("reverse must contain six booleans")

    def to_counts(self, angles) -> tuple[int, ...]:
        q = np.asarray(angles, dtype=float)
        if q.shape != (6,) or not np.isfinite(q).all():
            raise ValueError("expected six finite joint angles")
        ratio = np.clip((q - self.limits[:, 0]) /
                        (self.limits[:, 1] - self.limits[:, 0]), 0, 1)
        ratio = np.where(self.reverse, 1 - ratio, ratio)
        return tuple(int(v) for v in np.rint(np.clip(ratio * 10000, self.low, self.high)))
