#!/usr/bin/env python3
"""Binary-IPC worker entrypoint for :class:`RPHandProcessor` (DexPilot mode).

Supports both:
- ``InprocLane`` / ``SpawnLane`` via ``create_rphand_handler``
- ``ExternalPythonLane`` via CLI execution over binary stdin/stdout pipes
"""

from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path
import signal
import sys
from typing import Any, Callable

import numpy as np

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def _resolve_solver_factory(factory: Callable[..., Any] | str | None) -> Callable[..., Any] | None:
    if factory is None or callable(factory):
        return factory
    if not isinstance(factory, str) or ":" not in factory:
        raise ValueError(f"solver_factory must be callable or 'module:attr', got {factory!r}")
    module_name, attr_name = factory.split(":", 1)
    module = importlib.import_module(module_name)
    resolved = getattr(module, attr_name)
    if not callable(resolved):
        raise TypeError(f"solver_factory {factory!r} is not callable")
    return resolved


def create_rphand_handler(
    *,
    side: str,
    config_path: str | Path,
    solver_factory: Callable[..., Any] | str | None = None,
):
    """Build a stateful ``LaneHandler`` wrapping :class:`RPHandRetargeter`."""

    resolved_factory = _resolve_solver_factory(solver_factory)
    if resolved_factory is not None:
        solver = resolved_factory(side, config_path)
    else:
        from roboparty_teleop.processors.hands.dexpilot import RPHandRetargeter

        solver = RPHandRetargeter(side, config_path)

    def handle(
        arrays: dict[str, np.ndarray],
        meta: dict[str, Any],
        reset: bool,
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        if reset:
            solver.reset()
        points = np.asarray(arrays["points"], dtype=np.float64)
        angles = np.asarray(solver.solve(points), dtype=np.float64).reshape(6)
        counts = np.asarray(solver.mapping.to_counts(angles), dtype=np.int32).reshape(6)
        return (
            {"counts": counts, "angles": angles},
            {"side": side, "reset": bool(reset)},
        )

    return handle


def main() -> None:
    """Run the RP-Hand DexPilot binary IPC worker over stdin/stdout file descriptors."""

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", required=True, choices=("left", "right"), help="Hand side")
    parser.add_argument("--config", required=True, help="Path to RP-Hand DexPilot YAML config")
    parser.add_argument(
        "--solver-factory",
        default=None,
        help="Optional dotted 'module:callable' factory overriding RPHandRetargeter",
    )
    args = parser.parse_args()

    from roboparty_teleop.runtime.lanes import run_binary_worker_loop

    handler = create_rphand_handler(
        side=args.side,
        config_path=args.config,
        solver_factory=args.solver_factory,
    )
    run_binary_worker_loop(
        handler,
        read_fd=sys.stdin.fileno(),
        write_fd=sys.stdout.fileno(),
        ready_meta={
            "pid": os.getpid(),
            "worker": "rphand",
            "side": args.side,
            "config": str(Path(args.config).expanduser().resolve()),
        },
    )


if __name__ == "__main__":
    main()
