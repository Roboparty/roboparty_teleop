"""GMR backend and backward-compatible RP1 processor wrapper.

The adapter deliberately does not import GMR at module import time. This keeps
configuration validation and replay tests usable on machines without MuJoCo,
Pinocchio, or the GMR environment.
"""

from __future__ import annotations

import time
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
        **kwargs: Any,
    ) -> None:
        self._retargeter = retargeter
        self._factory = factory
        self._kwargs = kwargs
        self._last_gmr_duration_ms: float | None = None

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
            return retargeter.retarget(aligned_poses)
        finally:
            self._last_gmr_duration_ms = (
                time.perf_counter_ns() - started_ns
            ) / 1_000_000.0

    def start(self) -> None:
        """Construct GMR before frame handling so setup errors stay fatal."""

        self._get_retargeter()

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        data = getattr(self._get_retargeter(), "scaled_human_data", None)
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
            align_pelvis_xy_yaw=align_pelvis_xy_yaw,
            min_link_height_m=min_link_height_m,
            height_strategy=height_strategy,
            height_bootstrap_frames=height_bootstrap_frames,
            capture_visualization=capture_visualization,
            visualization_required=visualization_required,
            joint_count=joint_count,
        )
