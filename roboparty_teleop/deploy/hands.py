"""Open pose and smooth transitions for one dexterous hand."""

from __future__ import annotations

from typing import Sequence

HAND_TRANSITION_S = 0.3


class HandOutputPolicy:
    """Decide the six motor counts to send, given the hand Supervisor's answer.

    Stopped (before the first A, or after X): move to the open pose and keep
    sending it, or send nothing with ``open_on_stop=False``. Following: blend
    from the last sent command, then follow. Data lost: send nothing, so the
    hand keeps its grip until A or X.

    With ``open_on_stop=False`` the pose of the hand is unknown until the first
    command, so the first A starts at the operator's pose, not at a guess.
    """

    def __init__(
        self,
        open_counts: Sequence[int],
        *,
        transition_s: float = HAND_TRANSITION_S,
        open_on_stop: bool = True,
    ) -> None:
        self.open_on_stop = bool(open_on_stop)
        self._open = [float(value) for value in open_counts]
        self._transition_s = float(transition_s)
        self._last: list[float] | None = (
            list(self._open) if self.open_on_stop else None
        )
        self._start = list(self._open)
        self._key: object = "open"
        self._started_s = 0.0
        self._settled = True

    @property
    def stopped(self) -> bool:
        return not self.open_on_stop or (self._key == "open" and self._settled)

    def is_settled(self, release_id: int) -> bool:
        """Whether the blend of this release is over and its end was sent."""

        return self._settled and self._key == ("follow", release_id)

    def tick(
        self,
        counts: Sequence[int] | None,
        *,
        released: bool,
        lost: bool,
        release_id: int,
        now_s: float,
    ) -> tuple[int, ...] | None:
        if released and counts is not None:
            target, key = [float(value) for value in counts], ("follow", release_id)
        elif lost or not self.open_on_stop:
            self._key = None
            return None
        else:
            target, key = self._open, "open"
        if key != self._key:
            self._key, self._started_s = key, now_s
            self._start = list(target if self._last is None else self._last)
        elapsed = now_s - self._started_s
        self._settled = elapsed >= self._transition_s
        alpha = 1.0 if self._settled else elapsed / self._transition_s
        self._last = [a + alpha * (b - a) for a, b in zip(self._start, target)]
        return tuple(round(value) for value in self._last)
