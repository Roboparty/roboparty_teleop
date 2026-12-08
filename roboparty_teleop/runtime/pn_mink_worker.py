#!/usr/bin/env python3
"""Binary-IPC worker entrypoint for :class:`PNMinkBodyRetargeter`.

Supports both:
- ``SpawnLane`` via ``create_pn_mink_handler``
- ``ExternalPythonLane`` via CLI execution over binary stdin/stdout pipes
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import sys
from typing import Any

import numpy as np

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def create_pn_mink_handler(
    *,
    calibration: str | Path,
    robot_xml: str | Path | None = None,
    solver_backend: str | None = None,
    verify_sha256: bool = True,
    dt: float = 0.02,
):
    """Build a stateful ``LaneHandler`` wrapping :class:`PNMinkCoreSolver`."""

    from roboparty_teleop.processors.pn_mink import PNMinkCoreSolver, unpack_pn_poses

    solver = PNMinkCoreSolver(
        calibration=calibration,
        robot_xml=robot_xml,
        solver_backend=solver_backend,
        verify_sha256=verify_sha256,
    )
    default_dt = float(dt)

    def handle(
        arrays: dict[str, np.ndarray],
        meta: dict[str, Any],
        reset: bool,
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        if reset:
            solver.reset()
        poses = unpack_pn_poses(arrays["positions"], arrays["quaternions_wxyz"])
        step_dt = float(meta.get("dt", default_dt))
        source_time_s = meta.get("source_time_s")
        qpos = solver.retarget(poses, dt=step_dt, source_time_s=source_time_s)
        return {"qpos": qpos}, {"stats": solver.last_stats}

    return handle


def main() -> None:
    """Run the PN-mink binary IPC worker over stdin/stdout file descriptors."""

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibration", required=True, help="Path to PN calibration JSON")
    parser.add_argument("--robot-xml", default=None, help="Optional RP1 MJCF override")
    parser.add_argument("--solver-backend", default=None, help="Optional QP solver backend")
    parser.add_argument(
        "--no-verify-sha256",
        action="store_true",
        help="Skip MJCF sha256 verification against calibration JSON",
    )
    parser.add_argument("--dt", type=float, default=0.02, help="Default output step period (s)")
    args = parser.parse_args()

    from roboparty_teleop.runtime.lanes import run_binary_worker_loop

    handler = create_pn_mink_handler(
        calibration=args.calibration,
        robot_xml=args.robot_xml,
        solver_backend=args.solver_backend,
        verify_sha256=not args.no_verify_sha256,
        dt=args.dt,
    )
    run_binary_worker_loop(
        handler,
        read_fd=sys.stdin.fileno(),
        write_fd=sys.stdout.fileno(),
        ready_meta={
            "pid": os.getpid(),
            "worker": "pn_mink",
            "calibration": str(Path(args.calibration).expanduser().resolve()),
        },
    )


if __name__ == "__main__":
    main()
