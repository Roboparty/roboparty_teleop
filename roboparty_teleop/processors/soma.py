"""HHTools / SOMA live backend for the shared RP1 body processor."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from ..runtime.hhtools_client import HHToolsWorkerClient
from .body_retarget import scale_from_table


class SomaBodyRetargeter:
    """Send aligned PICO poses to an HHTools worker and remap the 31-D qpos."""

    def __init__(
        self,
        *,
        client: Any | None = None,
        python: str | None = None,
        robot: str = "rp1",
        calibration: str | None = None,
        calibration_reference: str = "pico",
        human_height: float = 1.75,
        apply_feet_stabilizer: bool = False,
        clip_floor_snap: bool = False,
        foot_clamp_anti_float: bool = False,
        foot_clamp_anti_penetration: bool = False,
        persist_ik_solver: bool = True,
        timeout_ms: float = 200.0,
        startup_timeout_ms: float = 120000.0,
        framerate: float = 50.0,
        ik_iterations: int = 24,
        warmup_frames: int = 8,
        rest_pose: str = "bind",
        joint_names: tuple[str, ...] | None = None,
    ) -> None:
        if client is None:
            if not python or not calibration:
                raise ValueError("SomaBodyRetargeter requires python and calibration unless a client is injected")
            client = HHToolsWorkerClient(
                python=python,
                robot=robot,
                calibration=calibration,
                calibration_reference=calibration_reference,
                human_height=human_height,
                apply_feet_stabilizer=apply_feet_stabilizer,
                clip_floor_snap=clip_floor_snap,
                foot_clamp_anti_float=foot_clamp_anti_float,
                foot_clamp_anti_penetration=foot_clamp_anti_penetration,
                persist_ik_solver=persist_ik_solver,
                timeout_ms=timeout_ms,
                startup_timeout_ms=startup_timeout_ms,
                framerate=framerate,
                ik_iterations=ik_iterations,
                warmup_frames=warmup_frames,
                rest_pose=rest_pose,
                joint_names=joint_names,
            )
        self._client = client
        self._last_scaled: dict[str, Any] | None = None
        self._scale_table: dict[str, float] = {}

    def start(self) -> None:
        starter = getattr(self._client, "start", None)
        if starter is not None:
            starter()

    def retarget(self, aligned_poses: Mapping[str, Any]) -> np.ndarray:
        qpos, scaled = self._client.retarget(aligned_poses)
        self._last_scaled = scaled
        return np.asarray(qpos, dtype=np.float64).reshape(-1)

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        return self._last_scaled

    def scale_for_anchor(self, anchor: str) -> float:
        return scale_from_table(self._scale_table, anchor)

    def on_tracking_lost(self) -> None:
        callback = getattr(self._client, "on_tracking_lost", None)
        if callback is not None:
            callback()
        self._last_scaled = None

    def visualization_source(self) -> Any:
        return None

    def close(self) -> None:
        closer = getattr(self._client, "close", None)
        if closer is not None:
            closer()
