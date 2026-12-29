"""Modular RP-Hand processor supporting controller, DexPilot, and none modes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import math
import os
from pathlib import Path
from typing import Any, Literal

import numpy as np

from ..paths import (
    DEFAULT_RPHAND_CONTROLLER_CONFIG,
    DEFAULT_RPHAND_DEXPILOT_CONFIG,
)
from ..runtime.lanes import (
    ExecutionLane,
    ExternalPythonLane,
    InprocLane,
    SpawnLane,
    ros_free_search_path,
)
from ..runtime.rphand_worker import create_rphand_handler
from .base import RobotReference
from .hands.controller import controller_target, load_controller_config
from .hands.dexpilot import TARGET_JOINT_NAMES
from .hands.pico_hand import hand_state_to_points
from .hands.pn_hand import pn_hand_to_points

HandSide = Literal["left", "right"]
HandRetargeterMode = Literal["controller", "dexpilot", "none"]
HandExecutionMode = Literal["inproc", "spawn", "external_python"]

_WORKER_FACTORY_PATH = "roboparty_teleop.runtime.rphand_worker:create_rphand_handler"
_WORKER_SCRIPT = Path(__file__).resolve().parents[1] / "runtime" / "rphand_worker.py"


class RPHandProcessor:
    """Modular RP-Hand processor for left or right dexterous hand retargeting.

    Modes:
    - ``none``: passthrough (returns ``None``, loads no solver).
    - ``controller``: runs in-process, maps ``frame.controllers[side]`` trigger/grip
      to six integer motor counts in ``[0, 10000]``.
    - ``dexpilot``: converts PICO 26-pose or PN 20-joint hand input to ``(6, 3)``
      wrist-local points and solves via ``InprocLane``, ``SpawnLane``, or
      ``ExternalPythonLane``.
    """

    def __init__(
        self,
        *,
        side: HandSide,
        retargeter: HandRetargeterMode = "controller",
        execution: HandExecutionMode = "inproc",
        name: str | None = None,
        config_path: str | Path | None = None,
        controller_config: str | Path | Mapping[str, Any] | None = None,
        require_controller_pose: bool = False,
        python: str | Path | None = None,
        timeout_ms: float = 500.0,
        startup_timeout_ms: float = 30000.0,
        pn_hand_options: Mapping[str, Any] | None = None,
        solver_factory: Callable[..., Any] | str | None = None,
    ) -> None:
        retargeter = str(retargeter).strip().lower()
        execution = str(execution).strip().lower()
        if side not in ("left", "right"):
            raise ValueError(f"RPHandProcessor side must be 'left' or 'right', got {side!r}")
        if retargeter not in ("controller", "dexpilot", "none"):
            raise ValueError(
                f"RPHandProcessor retargeter must be 'controller', 'dexpilot', or 'none', got {retargeter!r}"
            )
        if execution not in ("inproc", "spawn", "external_python"):
            raise ValueError(
                f"RPHandProcessor execution must be 'inproc', 'spawn', or 'external_python', got {execution!r}"
            )
        self.side: HandSide = side
        self.require_controller_pose = require_controller_pose
        self.retargeter: HandRetargeterMode = retargeter  # type: ignore[assignment]
        self.execution: HandExecutionMode = execution  # type: ignore[assignment]
        self.name: str = name or f"rp_hand_{side}"
        self.config_path = (
            DEFAULT_RPHAND_DEXPILOT_CONFIG
            if config_path in (None, "")
            else Path(config_path).expanduser().resolve()
        )
        self.python = None if python in (None, "") else str(Path(python).expanduser())
        if self.retargeter == "dexpilot" and self.execution == "external_python" and not self.python:
            raise ValueError("RPHandProcessor execution='external_python' requires python")
        self.timeout_s = float(timeout_ms) / 1000.0
        self.startup_timeout_s = float(startup_timeout_ms) / 1000.0
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("timeout_ms must be finite and positive")
        if not math.isfinite(self.startup_timeout_s) or self.startup_timeout_s <= 0:
            raise ValueError("startup_timeout_ms must be finite and positive")
        self.pn_hand_options = dict(pn_hand_options or {})
        self.solver_factory = solver_factory

        if self.retargeter == "none":
            self.required_components: frozenset[str] = frozenset()
            self.update_components: frozenset[str] = frozenset()
        elif self.retargeter == "controller":
            self.required_components = frozenset({"controllers"})
            self.update_components = frozenset(
                {f"controller:{side}:pose", f"controller:{side}:joy"}
            )
        else:
            self.required_components = frozenset({"hands"})
            self.update_components = frozenset({f"hand:{side}"})

        if self.retargeter != "none":
            cfg_source = (
                DEFAULT_RPHAND_CONTROLLER_CONFIG
                if controller_config is None and DEFAULT_RPHAND_CONTROLLER_CONFIG.exists()
                else controller_config
            )
            self._controller_cfg = load_controller_config(cfg_source, side=self.side)
        else:
            self._controller_cfg = None

        # The open pose of a DexPilot hand comes from the same presets.
        self.open_counts: tuple[int, ...] | None = (
            None
            if self._controller_cfg is None
            else controller_target((0.0, 0.0), self._controller_cfg)
        )

        self._lane: ExecutionLane | None = None
        self._pending_reset = False
        self._last_generation: int | None = None

    def start(self) -> None:
        """Start the underlying execution lane (no-op for ``none`` and ``controller``)."""
        if self.retargeter != "dexpilot":
            return
        if self._lane is not None:
            if self._lane.is_alive:
                return
            dead = self._lane
            self._lane = None
            dead.close()

        if self.execution == "inproc":
            handler = create_rphand_handler(
                side=self.side,
                config_path=self.config_path,
                solver_factory=self.solver_factory,
            )
            lane: ExecutionLane = InprocLane(handler)
        elif self.execution == "spawn":
            worker_kwargs: dict[str, Any] = {
                "side": self.side,
                "config_path": str(self.config_path),
            }
            if self.solver_factory is not None:
                worker_kwargs["solver_factory"] = self.solver_factory
            lane = SpawnLane(
                _WORKER_FACTORY_PATH,
                worker_kwargs=worker_kwargs,
                startup_timeout_s=self.startup_timeout_s,
                call_timeout_s=self.timeout_s,
                isolate_from_ros=True,
            )
        else:
            assert self.python is not None
            args = [
                "--side",
                self.side,
                "--config",
                str(self.config_path),
            ]
            if isinstance(self.solver_factory, str):
                args.extend(["--solver-factory", self.solver_factory])
            env = dict(os.environ)
            library_path = ros_free_search_path("LD_LIBRARY_PATH", python=self.python)
            env.pop("LD_LIBRARY_PATH", None)
            if library_path is not None:
                env["LD_LIBRARY_PATH"] = library_path
            lane = ExternalPythonLane(
                python=self.python,
                worker_script=_WORKER_SCRIPT,
                worker_args=args,
                env=env,
                startup_timeout_s=self.startup_timeout_s,
                call_timeout_s=self.timeout_s,
            )
        try:
            lane.start()
        except Exception:
            lane.close()
            raise
        self._lane = lane

    def reset(self) -> None:
        """Schedule a solver state reset on the next DexPilot solve."""
        self._pending_reset = True

    def on_tracking_lost(self) -> None:
        """Reset solver continuity after hand tracking loss."""
        self.reset()

    def component_timestamps(self, frame: Any) -> dict[str, int]:
        if self.retargeter == "none":
            return {}
        if self.retargeter == "controller":
            if self.side in getattr(frame, "controllers", {}):
                return {"controllers": int(getattr(frame, "timestamp_ns", 0))}
            return {}
        hand = getattr(frame, "hands", {}).get(self.side)
        if hand is not None:
            ts = int(getattr(hand, "timestamp_ns", 0) or getattr(frame, "timestamp_ns", 0))
            return {"hands": ts}
        return {}

    def _extract_points(self, hand: Any) -> np.ndarray | None:
        if hand is None:
            return None
        if getattr(hand, "active", None) is False:
            return None
        joints = getattr(hand, "joints", None)
        if joints is not None:
            return hand_state_to_points(hand, self.side)
        pn_joints = getattr(hand, "pn_joints", None)
        if pn_joints is not None:
            return pn_hand_to_points(pn_joints, self.side, options=self.pn_hand_options)
        if isinstance(hand, Mapping):
            return pn_hand_to_points(hand, self.side, options=self.pn_hand_options)
        return None

    def process(self, frame: Any) -> RobotReference | None:
        """Convert one frame into a 6-count RP-Hand :class:`RobotReference`, or ``None``."""
        if self.retargeter == "none":
            return None

        sequence_id = int(getattr(frame, "sequence_id", getattr(frame, "sequence", 0)) or 0)
        timestamp_ns = int(getattr(frame, "source_timestamp_ns", getattr(frame, "timestamp_ns", 0)) or 0)

        if self.retargeter == "controller":
            controllers = getattr(frame, "controllers", {}) or {}
            controller = controllers.get(self.side)
            if controller is None:
                return None
            # A disconnected SDK can return zero trigger/grip and an invalid pose.
            # Only output-bound hands need this tracking proof; offline mapping
            # still accepts trigger/grip alone. Button handling stays independent.
            if self.require_controller_pose and getattr(controller, "pose", None) is None:
                return None
            trigger = getattr(controller, "trigger", None)
            grip = getattr(controller, "grip", None)
            if trigger is None or grip is None:
                return None
            assert self._controller_cfg is not None
            counts = controller_target((trigger, grip), self._controller_cfg)
            return RobotReference(
                sequence_id=sequence_id,
                source_timestamp_ns=timestamp_ns,
                processor=self.name,
                joint_position=counts,
                metadata={
                    "side": self.side,
                    "retargeter": "controller",
                    "joint_names": TARGET_JOINT_NAMES,
                    "counts": counts,
                },
            )

        # DexPilot mode
        hands = getattr(frame, "hands", {}) or {}
        hand = hands.get(self.side)
        generation = getattr(hand, "generation", None) if hand is not None else None
        if (
            generation is not None
            and self._last_generation is not None
            and generation != self._last_generation
        ):
            self._pending_reset = True
        if generation is not None:
            self._last_generation = generation

        points = self._extract_points(hand)
        if points is None:
            self.on_tracking_lost()
            return None

        self.start()
        assert self._lane is not None
        reset_flag = self._pending_reset
        result = self._lane.call(
            {"points": np.asarray(points, dtype=np.float32)},
            meta={"side": self.side},
            reset=reset_flag,
            timeout_s=self.timeout_s,
        )
        self._pending_reset = False

        raw_counts = np.asarray(result.arrays["counts"], dtype=np.int64).reshape(6)
        counts = tuple(int(max(0, min(10000, int(v)))) for v in raw_counts)
        angles_arr = result.arrays.get("angles")
        angles = None if angles_arr is None else tuple(float(a) for a in np.asarray(angles_arr).reshape(6))
        return RobotReference(
            sequence_id=sequence_id,
            source_timestamp_ns=timestamp_ns,
            processor=self.name,
            joint_position=counts,
            metadata={
                "side": self.side,
                "retargeter": "dexpilot",
                "execution": self.execution,
                "joint_names": TARGET_JOINT_NAMES,
                "counts": counts,
                "angles": angles,
                "reset": bool(result.meta.get("reset", reset_flag)),
            },
        )

    def close(self) -> None:
        """Shut down the execution lane if running."""
        lane = self._lane
        self._lane = None
        if lane is not None:
            lane.close()
