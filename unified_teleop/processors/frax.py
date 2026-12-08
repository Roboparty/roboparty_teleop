"""FRAX live backend for the shared RP1 body processor.

FRAX needs JAX >= 0.9.1 (Python >= 3.11), so it runs in its own interpreter
(``FRAX_PYTHON``) behind a JSON-line worker, like the HHTools backend.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

import numpy as np

from ..runtime.frax_client import FraxWorkerClient
from .body_retarget import scale_from_table


class FraxBodyRetargeter:
    """Send aligned PICO poses to the FRAX worker and return the 35-D qpos."""

    def __init__(
        self,
        *,
        client: Any | None = None,
        python: str | None = None,
        urdf: str | None = None,
        ik_config: str | None = None,
        spheres: str | None = None,
        human_height: float = 1.75,
        framerate: float = 50.0,
        timeout_ms: float = 200.0,
        startup_timeout_ms: float = 120000.0,
        joint_names: tuple[str, ...] | None = None,
        **worker_options: Any,
    ) -> None:
        if client is None:
            missing = [
                name
                for name, value in (("python", python), ("urdf", urdf), ("ik_config", ik_config), ("spheres", spheres))
                if not value
            ]
            if missing:
                raise ValueError(f"FraxBodyRetargeter requires {', '.join(missing)} unless a client is injected")
            if not joint_names:
                raise ValueError("FraxBodyRetargeter requires joint_names")
            client = FraxWorkerClient(
                python=str(python),
                worker_options={
                    **worker_options,
                    "urdf": str(urdf),
                    "ik_config": str(ik_config),
                    "spheres": str(spheres),
                    "human_height": float(human_height),
                    "rate_hz": float(framerate),
                },
                joint_names=tuple(joint_names),
                timeout_ms=timeout_ms,
                startup_timeout_ms=startup_timeout_ms,
            )
        self._client = client
        self._last_scaled: dict[str, Any] | None = None
        self._last_duration_ms: float | None = None

    @property
    def last_gmr_duration_ms(self) -> float | None:
        """Round trip of the latest worker request (solve plus IPC)."""

        return self._last_duration_ms

    @property
    def last_worker_result(self) -> Mapping[str, Any]:
        return dict(getattr(self._client, "last_result", {}) or {})

    def start(self) -> None:
        starter = getattr(self._client, "start", None)
        if starter is not None:
            starter()

    def retarget(self, aligned_poses: Mapping[str, Any]) -> np.ndarray:
        self._last_duration_ms = None
        started_ns = time.perf_counter_ns()
        try:
            qpos, scaled = self._client.retarget(aligned_poses)
        finally:
            self._last_duration_ms = (time.perf_counter_ns() - started_ns) / 1_000_000.0
        self._last_scaled = scaled
        return np.asarray(qpos, dtype=np.float64).reshape(-1)

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        return self._last_scaled

    def scale_for_anchor(self, anchor: str) -> float:
        return scale_from_table({}, anchor)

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
