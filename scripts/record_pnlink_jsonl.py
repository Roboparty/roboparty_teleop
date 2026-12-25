#!/usr/bin/env python3
"""Record live PN-Link body frames to a JSONL clip.

The clip uses the ``local_joints`` replay format, so it plays back through
``PNLinkPollingSource(provider="jsonl")`` and ``scripts/compare_pn_retargeters.py``.
It owns the PN-Link UDP port, so stop teleop before recording.

    .venv/bin/python scripts/record_pnlink_jsonl.py --out data/pn/walk_001.jsonl --seconds 60
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Callable, TextIO

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from roboparty_teleop.sources.pnlink import (  # noqa: E402
    PNJointRecord,
    PNLinkNetworkConfig,
    PNLinkPollingSource,
)


def frame_record(timestamp_ns: int, joints: list[PNJointRecord]) -> dict[str, Any]:
    return {
        "timestamp_ns": int(timestamp_ns),
        "local_joints": [
            {"name": j.name, "position": list(j.position),
             "quaternion_wxyz": list(j.quaternion_wxyz), "parent": j.parent}
            for j in joints
        ],
        "native_axes": True,
        "position_scale": 0.01,
    }


def record(
    source: Any,
    stream: TextIO,
    *,
    seconds: float,
    poll_period_s: float = 0.002,
    clock: Callable[[], int] = time.monotonic_ns,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Write every new avatar update for ``seconds``; return the frame count."""

    deadline = clock() + int(seconds * 1e9)
    frames = 0
    while clock() < deadline:
        joints = source.poll_local_joints()
        if joints is None:
            sleep(poll_period_s)
            continue
        stream.write(json.dumps(frame_record(clock(), joints), separators=(",", ":")) + "\n")
        frames += 1
    return frames


def main(argv: list[str] | None = None) -> int:
    defaults = PNLinkNetworkConfig()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--sdk-dir", type=Path)
    parser.add_argument("--local-ip", default=defaults.local_ip)
    parser.add_argument("--local-port", type=int, default=defaults.local_port)
    parser.add_argument("--server-ip", default=defaults.server_ip)
    parser.add_argument("--server-port", type=int, default=defaults.server_port)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists; pick a new file")

    source = PNLinkPollingSource(
        PNLinkNetworkConfig(args.local_ip, args.local_port, args.server_ip, args.server_port),
        sdk_dir=args.sdk_dir,
        provider="sdk",
    )
    source.start()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.out.open("w", encoding="utf-8") as stream:
            print(f"recording {args.seconds:.0f} s to {args.out} (Ctrl-C stops early)")
            try:
                frames = record(source, stream, seconds=args.seconds)
            except KeyboardInterrupt:
                frames = None
    finally:
        source.close()
    if frames is None:
        frames = sum(1 for _ in args.out.open(encoding="utf-8"))
    print(f"wrote {frames} frames")
    return 0 if frames else 1


if __name__ == "__main__":
    raise SystemExit(main())
