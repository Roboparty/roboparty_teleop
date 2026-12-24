"""Idle stand, start/stop, and blend policy for RP1 deploy inference."""

from __future__ import annotations

import math
import threading
from typing import Any, Mapping, Sequence

from ..contract import STOP_HELD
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
_NO_FRESH_FRAME = "No fresh XR/GMR reference frame is available"


class DeployReferencePolicy:
    """Always-on reference publisher independent of Supervisor gating.

    The Supervisor still tracks GMR health for the viewer. This policy owns the
    pose sent to ``rp1_deploy_new`` inference: idle stand until start, a
    fixed-step blend, then aligned live frames. Live GMR frames receive the
    configured root/joint offsets at ingest; the idle stand is left unchanged.
    A source timeout or stop blends back to the idle stand.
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
        source_timeout_ms: float = 1000.0,
    ) -> None:
        if transition_steps < 0:
            raise ValueError("transition_steps cannot be negative")
        if source_timeout_ms <= 0:
            raise ValueError("source_timeout_ms must be positive")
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
        self.source_timeout_ms = float(source_timeout_ms)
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
        self._waiting_for_live = False
        self._last_published = list(self._idle)
        self._last_live: list[float] | None = None
        self._last_live_age_ms: float | None = None
        self._transition_anchor = list(self._idle)
        self._transition_target = list(self._idle)
        self._transition_index = 0
        self._source_origin = list(self._idle[:3])
        self._alignment_delta = (1.0, 0.0, 0.0, 0.0)
        self._prev_right = False
        self._prev_left = False
        self._start_block: str | None = None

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
    def waiting_for_live(self) -> bool:
        with self._lock:
            return self._waiting_for_live

    @property
    def in_stand(self) -> bool:
        """True only when settled in the idle stand with no pending start."""

        with self._lock:
            return self._mode == _IDLE and not self._waiting_for_live

    def cancel_pending_start(self) -> None:
        with self._lock:
            self._waiting_for_live = False

    def set_start_block(self, reason: str | None) -> None:
        """Refuse every start request (button, service, API) while ``reason`` is set.

        Setting a block also drops a pending button start so that lifting the
        block can never turn into a delayed, unrequested follow.
        """

        with self._lock:
            self._start_block = None if reason is None else str(reason)
            if self._start_block is not None:
                self._waiting_for_live = False

    @property
    def live_requested(self) -> bool:
        """True while following or blending toward live, false in stand."""

        with self._lock:
            return self._mode in {_LIVE, _TO_LIVE}

    def observe_buttons(
        self,
        *,
        right_primary: bool | None,
        right_secondary: bool | None = False,
        left_primary: bool | None = False,
        allow_start: bool = True,
    ) -> bool:
        """Apply PICO/keyboard primary edges.

        ``allow_start=False`` consumes a right-A rising edge without starting,
        so a press made while input is locked cannot fire after the unlock.
        Stop (left X) is never masked.
        """

        del right_secondary
        with self._lock:
            if left_primary is not None:
                left = bool(left_primary)
                if left and not self._prev_left:
                    self._request_stop_locked()
                self._prev_left = left
            if right_primary is not None:
                right = bool(right_primary)
                if right and not self._prev_right and allow_start:
                    self._request_start_locked(wait=True)
                self._prev_right = right
            return self._mode == _LIVE

    def request_start(self, *, wait: bool = False) -> str | None:
        with self._lock:
            return self._request_start_locked(wait=wait)

    def request_stop(self) -> None:
        with self._lock:
            self._request_stop_locked()

    def tick(
        self,
        live_payload: Mapping[str, Any] | None,
        live_age_ms: float | None,
    ) -> dict[str, Any]:
        with self._lock:
            live = self._ingest_live(payload_vector(live_payload, joint_count=self._joint_count))
            self._last_live = live
            self._last_live_age_ms = live_age_ms
            fresh = self._is_fresh(live_age_ms) and live is not None

            if self._waiting_for_live and fresh:
                self._begin_switch("live", live)
                self._waiting_for_live = False

            if self._mode in {_LIVE, _TO_LIVE} and not fresh:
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

    def _request_start_locked(self, *, wait: bool) -> str | None:
        if self._start_block is not None:
            return self._start_block
        if self._prev_left:
            return STOP_HELD
        live = self._last_live
        if live is not None and self._is_fresh(self._last_live_age_ms):
            self._waiting_for_live = False
            if not self.live_requested:
                self._begin_switch("live", live)
            return None
        if wait:
            self._waiting_for_live = True
            return None
        return _NO_FRESH_FRAME

    def _request_stop_locked(self) -> None:
        self._waiting_for_live = False
        if self._mode not in {_IDLE, _TO_IDLE}:
            self._begin_switch("idle", self._idle)

    def _is_fresh(self, age_ms: float | None) -> bool:
        return age_ms is not None and age_ms < self.source_timeout_ms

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
