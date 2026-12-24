"""Stand pose and smooth transitions for a real RP1."""

from __future__ import annotations

import math
import threading
from typing import Any, Mapping, Sequence

from .frames import (
    align_live_vector,
    apply_local_pitch_wxyz,
    interpolate_vector,
    match_quat_hemisphere,
    normalize_quat_wxyz,
    payload_vector,
    quat_conjugate_wxyz,
    quat_multiply_wxyz,
    vector_payload,
    yaw_quat_wxyz,
)

_IDLE = "idle"
_TO_LIVE = "to_live"
_LIVE = "live"
_TO_IDLE = "to_idle"


class DeployReferencePolicy:
    """Turn the Supervisor's decision into a pose that is safe to send every tick.

    The Supervisor alone decides whether to follow. This policy decides how the
    robot gets there: stand until released, blend to the aligned live frames
    over a fixed number of steps, and blend back to the stand when blocked. It
    always returns a pose, because the robot expects a continuous stream. Live
    frames receive the configured root/joint offsets at ingest; the idle stand
    is left unchanged.
    """

    def __init__(
        self,
        *,
        processor: str,
        idle_root_position: Sequence[float],
        idle_root_orientation: Sequence[float],
        idle_joint_position: Sequence[float],
        publish_joint_offsets: Sequence[float] | None = None,
        publish_root_pitch_offset: float = 0.0,
        publish_root_height_offset: float = 0.0,
        transition_steps: int = 100,
    ) -> None:
        if transition_steps < 0:
            raise ValueError("transition_steps cannot be negative")
        joints = [float(value) for value in idle_joint_position]
        if len(joints) not in {24, 28}:
            raise ValueError("idle_joint_position must contain 24 or 28 joints")
        offsets = [0.0] * len(joints)
        if publish_joint_offsets is not None:
            offsets = [float(value) for value in publish_joint_offsets]
            if len(offsets) != len(joints):
                raise ValueError("publish_joint_offsets must match idle_joint_position")
        self.processor = str(processor)
        self.transition_steps = int(transition_steps)
        self._joint_count = len(joints)
        self._publish_joint_offsets = offsets
        self._publish_root_pitch_offset = float(publish_root_pitch_offset)
        self._publish_root_height_offset = float(publish_root_height_offset)
        if not math.isfinite(self._publish_root_pitch_offset):
            raise ValueError("publish_root_pitch_offset must be finite")
        if not math.isfinite(self._publish_root_height_offset):
            raise ValueError("publish_root_height_offset must be finite")
        self._idle = (
            [float(value) for value in idle_root_position]
            + list(normalize_quat_wxyz(idle_root_orientation))
            + joints
        )
        if len(self._idle) != 7 + self._joint_count:
            raise ValueError("idle root pose must contain 3 position and 4 quaternion values")
        self._lock = threading.RLock()
        self._mode = _IDLE
        self._pending = "idle"
        self._release_id = 0
        self._last_published = list(self._idle)
        self._transition_anchor = list(self._idle)
        self._transition_target = list(self._idle)
        self._transition_index = 0
        self._source_origin = list(self._idle[:3])
        self._alignment_delta = (1.0, 0.0, 0.0, 0.0)

    @property
    def mode(self) -> str:
        with self._lock:
            if self._mode in {_TO_LIVE, _TO_IDLE}:
                return "transition"
            return self._mode

    @property
    def following(self) -> bool:
        with self._lock:
            return self._mode == _LIVE

    @property
    def live_requested(self) -> bool:
        """True while following or blending toward live, false in stand."""

        with self._lock:
            return self._mode in {_LIVE, _TO_LIVE}

    def tick(
        self,
        live_payload: Mapping[str, Any] | None,
        *,
        released: bool,
        release_id: int,
    ) -> dict[str, Any]:
        """Return the pose for this output cycle.

        Only a new ``release_id`` starts a blend to live. A stop and restart
        between two ticks therefore still blends instead of jumping.
        """

        with self._lock:
            live = self._ingest_live(payload_vector(live_payload, joint_count=self._joint_count))
            follow = released and live is not None
            if follow and release_id != self._release_id:
                self._release_id = release_id
                self._begin_switch("live", live)
            elif not follow and self._mode in {_LIVE, _TO_LIVE}:
                self._begin_switch("idle", self._idle)
                return self._publish(self._last_published)

            if self._mode == _TO_LIVE:
                self._transition_target = self._align(live)
                return self._step_transition()
            if self._mode == _TO_IDLE:
                return self._step_transition()
            if self._mode == _LIVE:
                return self._publish(self._align(live))
            return self._publish(self._last_published if self._last_published else self._idle)

    def _ingest_live(self, live: list[float] | None) -> list[float] | None:
        if live is None:
            return None
        ingested = list(live)
        if self._publish_root_height_offset:
            ingested[2] += self._publish_root_height_offset
        if self._publish_root_pitch_offset:
            ingested[3:7] = list(
                apply_local_pitch_wxyz(ingested[3:7], self._publish_root_pitch_offset)
            )
        if any(self._publish_joint_offsets):
            ingested[7:] = [
                joint + offset
                for joint, offset in zip(ingested[7:], self._publish_joint_offsets)
            ]
        return ingested

    def _begin_switch(self, pending: str, first: Sequence[float]) -> None:
        first = [float(value) for value in first]
        self._pending = pending
        self._transition_anchor = list(self._last_published)
        self._source_origin = list(first[:3])
        self._alignment_delta = normalize_quat_wxyz(
            quat_multiply_wxyz(
                yaw_quat_wxyz(self._transition_anchor[3:7]),
                quat_conjugate_wxyz(yaw_quat_wxyz(first[3:7])),
            )
        )
        self._transition_target = self._align(first)
        self._transition_index = 0
        if self.transition_steps <= 0:
            self._mode = _LIVE if pending == "live" else _IDLE
            self._last_published = list(self._transition_target)
            return
        self._mode = _TO_LIVE if pending == "live" else _TO_IDLE

    def _align(self, source: Sequence[float] | None) -> list[float]:
        if source is None:
            return list(self._transition_target)
        return align_live_vector(
            source,
            source_origin=self._source_origin,
            transition_anchor=self._transition_anchor,
            alignment_delta=self._alignment_delta,
        )

    def _step_transition(self) -> dict[str, Any]:
        steps = max(1, self.transition_steps)
        alpha = min(1.0, float(self._transition_index + 1) / float(steps))
        output = interpolate_vector(self._transition_anchor, self._transition_target, alpha)
        self._transition_index += 1
        if self._transition_index >= steps:
            self._mode = _LIVE if self._pending == "live" else _IDLE
        return self._publish(output)

    def _publish(self, vector: Sequence[float]) -> dict[str, Any]:
        values = [float(value) for value in vector]
        values[3:7] = match_quat_hemisphere(values[3:7], self._last_published[3:7])
        self._last_published = values
        return vector_payload(values, processor=self.processor)
