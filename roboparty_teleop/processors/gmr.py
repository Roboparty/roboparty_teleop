# Robot-foot height alignment adapted from the UFO RP1 XRobotRetargeter.
# Original G1 source: https://github.com/Axellwppr/motion_tracking (sim2real)
# Commit: 0d5ba31e33397f3543d350d98b637e26d92f470a
# Companion RP1 mapping: assets/gmr/xrobot_to_rp1_ufo.json.
# Its numeric parameters are preserved; wrist names match the existing RP1 model.
#
# MIT License
#
# Copyright (c) 2026 Axell
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""GMR backend and backward-compatible RP1 processor wrapper.

The adapter deliberately does not import GMR at module import time. This keeps
configuration validation and replay tests usable on machines without MuJoCo,
Pinocchio, or the GMR environment.
"""

from __future__ import annotations

import time
import math
from typing import Any, Callable, Mapping

from .body_alignment import LiveBodyAligner
from .body_retarget import (
    RP1BodyProcessor,
    complete_scaled_human_data,
    human_visualization_layer,
    robot_visualization_layer,
    scale_from_table,
)


# Compatibility aliases for the previous gmr.py helper names.
_human_visualization_layer = human_visualization_layer
_complete_scaled_human_data = complete_scaled_human_data
_robot_visualization_layer = robot_visualization_layer


def _scale_for_anchor(retargeter: Any, anchor: str) -> float:
    return scale_from_table(getattr(retargeter, "human_scale_table", {}), anchor)


class GMRBodyRetargeter:
    """Duck-type BodyRetargeter around GeneralMotionRetargeting or a test double."""

    def __init__(
        self,
        retargeter: Any | None = None,
        *,
        factory: Callable[..., Any] | None = None,
        robot_height_target: float | None = None,
        robot_height_bootstrap_frames: int = 10,
        **kwargs: Any,
    ) -> None:
        self._retargeter = retargeter
        self._factory = factory
        self._kwargs = kwargs
        self._last_gmr_duration_ms: float | None = None
        if robot_height_target is not None and not math.isfinite(float(robot_height_target)):
            raise ValueError("robot_height_target must be finite")
        if type(robot_height_bootstrap_frames) is not int or robot_height_bootstrap_frames <= 0:
            raise ValueError("robot_height_bootstrap_frames must be a positive integer")
        self.robot_height_target = robot_height_target
        self._height_bootstrap_frames = robot_height_bootstrap_frames
        self._height_samples = 0
        self._baseline_z = None
        self._height_shift = 0.0

    @property
    def last_gmr_duration_ms(self) -> float | None:
        """Wall duration of the latest solver call, excluding setup/FK/viewer."""

        return self._last_gmr_duration_ms

    def _get_retargeter(self) -> Any:
        if self._retargeter is None:
            if self._factory is None:
                raise RuntimeError(
                    "RP1 GMR retargeter is not configured. Pass a GMR instance "
                    "or a factory that constructs GeneralMotionRetargeting."
                )
            self._retargeter = self._factory(**self._kwargs)
        return self._retargeter

    def retarget(self, aligned_poses: Mapping[str, Any]) -> Any:
        self._last_gmr_duration_ms = None
        retargeter = self._get_retargeter()
        started_ns = time.perf_counter_ns()
        try:
            qpos = retargeter.retarget(aligned_poses)
            if self.robot_height_target is not None:
                import numpy as np
                feet = [retargeter.model.body(f"{side}_ankle_roll_link").id
                        for side in ("left", "right")]
                z = float(np.min(retargeter.configuration.data.xpos[feet, 2]))
                if not np.isfinite(qpos).all() or not math.isfinite(z):
                    raise ValueError("IK produced a non-finite reference")
                self._height_samples += 1
                if self._baseline_z is None:
                    self._baseline_z = z
                elif self._height_samples <= self._height_bootstrap_frames:
                    self._baseline_z = min(self._baseline_z, z)
                self._height_shift = float(self.robot_height_target) - self._baseline_z
                qpos = qpos.astype(np.float32, copy=True)
                qpos[2] += self._height_shift
            return qpos
        finally:
            self._last_gmr_duration_ms = (
                time.perf_counter_ns() - started_ns
            ) / 1_000_000.0

    def start(self) -> None:
        """Construct GMR before frame handling so setup errors stay fatal."""

        self._get_retargeter()

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        data = getattr(self._get_retargeter(), "scaled_human_data", None)
        if isinstance(data, Mapping) and self.robot_height_target is not None:
            import numpy as np
            data = {name: (np.asarray(p, dtype=np.float32).copy(), np.asarray(q, dtype=np.float32))
                    for name, (p, q) in data.items()}
            for p, _ in data.values():
                p[2] += self._height_shift
        return data if isinstance(data, Mapping) else None

    def scale_for_anchor(self, anchor: str) -> float:
        return _scale_for_anchor(self._get_retargeter(), anchor)

    def on_tracking_lost(self) -> None:
        return None

    def visualization_source(self) -> Any:
        return self._retargeter

    def close(self) -> None:
        closer = getattr(self._retargeter, "close", None)
        if closer is not None:
            closer()


class RP1GMRProcessor(RP1BodyProcessor):
    name = "rp1_gmr"

    def __init__(
        self,
        retargeter: Any | None = None,
        *,
        factory: Callable[..., Any] | None = None,
        reference_builder: Callable[[Any, Any], dict[str, Any]] | None = None,
        body_aligner: LiveBodyAligner | None = None,
        skeleton: Any = None,
        align_pelvis_xy_yaw: bool = True,
        min_link_height_m: float = 0.01,
        height_strategy: str = "bootstrap",
        height_bootstrap_frames: int = 30,
        capture_visualization: bool = False,
        visualization_required: bool = False,
        joint_count: int = 24,
        backend: Any | None = None,
        name: str = "rp1_gmr",
        **kwargs: Any,
    ) -> None:
        if backend is None:
            backend = GMRBodyRetargeter(retargeter, factory=factory, **kwargs)
        super().__init__(
            backend,
            name=name,
            reference_builder=reference_builder,
            body_aligner=body_aligner,
            skeleton=skeleton,
            align_pelvis_xy_yaw=align_pelvis_xy_yaw,
            min_link_height_m=min_link_height_m,
            height_strategy=height_strategy,
            height_bootstrap_frames=height_bootstrap_frames,
            capture_visualization=capture_visualization,
            visualization_required=visualization_required,
            joint_count=joint_count,
        )
