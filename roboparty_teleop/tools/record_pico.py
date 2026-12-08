"""Record normalized PICO body tracking and write an HHTools Motion NPZ.

One command covers the previous record + convert steps::

    ./scripts/record_pico_npz.sh --name calib_stand --duration 5

The teleop 3.10 environment talks to XRobot. HHTools is not imported.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import math
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any

from ..acquisition import AcquisitionPlan
from ..contract import BODY_JOINT_NAMES, BodyState
from ..normalizer import XRobotFrameNormalizer
from ..runtime.interrupt import restore_default_signals, run_with_timeout
from ..sources.xrobot import XRobotPollingSource
from .pico_npz import (
    RecordedPicoClip,
    clip_from_named_poses,
    load_raw_pico_clip,
    write_pico_outputs,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_ROOT = PROJECT_ROOT / "data" / "pico"


def default_clip_name() -> str:
    return datetime.now().strftime("pico_%Y%m%d_%H%M%S")


def resolve_output_paths(
    *,
    name: str,
    out: str | None,
    raw: str | None,
    no_raw: bool,
    data_root: Path = DEFAULT_DATA_ROOT,
) -> tuple[Path, Path | None]:
    hhtools_path = Path(out).expanduser() if out else data_root / "npz" / f"{name}.npz"
    if no_raw:
        return hhtools_path, None
    raw_path = Path(raw).expanduser() if raw else data_root / "raw" / f"{name}.npz"
    return hhtools_path, raw_path


def wait_before_record(
    delay_s: float,
    *,
    stop_event: threading.Event | None = None,
    clock: Any = time,
) -> None:
    """Count down before capturing frames so the operator can stand still."""

    if delay_s <= 0:
        return
    stop_event = stop_event or threading.Event()
    delay_s = float(delay_s)
    print(
        f"Recording starts in {delay_s:.0f}s. Get into a standing pose.",
        file=sys.stderr,
    )
    deadline = clock.monotonic() + delay_s
    last_shown: int | None = None
    while not stop_event.is_set():
        remaining = deadline - clock.monotonic()
        if remaining <= 0:
            break
        shown = int(math.ceil(remaining))
        if shown > 0 and shown != last_shown:
            print(f"{shown}…", file=sys.stderr)
            last_shown = shown
        clock.sleep(min(0.2, remaining))
    if stop_event.is_set():
        raise RuntimeError("recording cancelled during the start delay")
    print("Recording now.", file=sys.stderr)


def record_pico_body(
    source: XRobotPollingSource,
    *,
    name: str,
    rate_hz: float = 50.0,
    duration_s: float | None = None,
    wait_timeout_s: float = 30.0,
    stop_event: threading.Event | None = None,
    operator: str = "",
    normalizer: XRobotFrameNormalizer | None = None,
    clock: Any = time,
) -> RecordedPicoClip:
    """Poll XRobot, keep unique Body timestamps, return a normalized clip."""

    if rate_hz <= 0:
        raise ValueError("rate_hz must be positive")
    normalizer = normalizer or XRobotFrameNormalizer()
    stop_event = stop_event or threading.Event()
    period = 1.0 / float(rate_hz)
    frames: list[dict[str, list[list[float]]]] = []
    timestamps: list[int] = []
    last_body_timestamp: int | None = None
    started_monotonic: float | None = None
    deadline = None
    waited = clock.monotonic()

    print("Waiting for PICO body tracking…", file=sys.stderr)
    while not stop_event.is_set():
        loop_started = clock.monotonic()
        raw = source.poll()
        if raw is None:
            if clock.monotonic() - waited >= wait_timeout_s and not frames:
                raise TimeoutError(
                    f"no PICO body frame within {wait_timeout_s:.1f}s; "
                    "check XRoboToolkit PC Service, headset connection, and Swift body tracking"
                )
            remaining = period - (clock.monotonic() - loop_started)
            if remaining > 0:
                clock.sleep(remaining)
            continue
        frame = normalizer.normalize(raw)
        body = frame.body
        if not isinstance(body, BodyState) or len(body.poses) != len(BODY_JOINT_NAMES):
            remaining = period - (clock.monotonic() - loop_started)
            if remaining > 0:
                clock.sleep(remaining)
            continue
        body_timestamp = int(body.timestamp_ns)
        if last_body_timestamp is not None and body_timestamp == last_body_timestamp:
            remaining = period - (clock.monotonic() - loop_started)
            if remaining > 0:
                clock.sleep(remaining)
            continue
        last_body_timestamp = body_timestamp
        if started_monotonic is None:
            started_monotonic = clock.monotonic()
            if duration_s is not None and duration_s > 0:
                deadline = started_monotonic + float(duration_s)
            print(
                f"Recording {name!r}"
                + (f" for {duration_s:.1f}s" if deadline is not None else " until Ctrl-C"),
                file=sys.stderr,
            )
        frames.append(body.to_named_pose_dict())
        timestamps.append(body_timestamp)
        if deadline is not None and clock.monotonic() >= deadline:
            break
        remaining = period - (clock.monotonic() - loop_started)
        if remaining > 0:
            clock.sleep(remaining)

    if not frames:
        raise RuntimeError("recording stopped before any unique PICO body frame arrived")
    print(f"Captured {len(frames)} unique body frames.", file=sys.stderr)
    return clip_from_named_poses(
        frames,
        timestamps,
        name=name,
        poll_rate_hz=rate_hz,
        operator=operator,
    )


def _install_stop_handler(stop_event: threading.Event) -> None:
    def _handle(signum: int, _frame: Any) -> None:
        if stop_event.is_set():
            restore_default_signals()
            signal.raise_signal(signum)
            return
        print(f"\nReceived signal {signum}; finishing clip…", file=sys.stderr)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle)


def close_source(source: Any, *, timeout_s: float = 2.0) -> bool:
    """Close the XRobot client without hanging the recorder.

    The native SDK ``close()`` can block forever on its feedback thread.
    Run it on a daemon thread and give up after ``timeout_s`` so the
    process can exit and a later Ctrl-C still uses the default handler.
    """

    return run_with_timeout(
        source.close,
        timeout_s=timeout_s,
        name="XRobot sdk.close()",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Record normalized PICO body tracking and write an HHTools Motion NPZ. "
            "Use --from-raw to convert an existing recording without the headset."
        )
    )
    parser.add_argument("--name", help="clip stem (default: pico_YYYYmmdd_HHMMSS)")
    parser.add_argument("--out", help="HHTools NPZ path (default: data/pico/npz/NAME.npz)")
    parser.add_argument("--raw", help="raw 24-point NPZ path (default: data/pico/raw/NAME.npz)")
    parser.add_argument("--no-raw", action="store_true", help="do not write the raw sidecar")
    parser.add_argument(
        "--from-raw",
        dest="from_raw",
        help="convert an existing raw PICO NPZ instead of recording",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=5.0,
        help="seconds to wait after launch before capturing frames (default: 5)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="seconds to record after the first body frame; 0 means until Ctrl-C",
    )
    parser.add_argument("--rate-hz", type=float, default=50.0, help="poll rate while recording")
    parser.add_argument(
        "--wait-timeout",
        type=float,
        default=30.0,
        help="seconds to wait for the first body frame",
    )
    parser.add_argument("--operator", default="", help="optional operator id stored in NPZ metadata")
    parser.add_argument(
        "--data-root",
        default=str(DEFAULT_DATA_ROOT),
        help="directory that contains raw/ and npz/ when --out/--raw are omitted",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    sdk: Any | None = None,
    install_signals: bool = True,
    close_timeout_s: float = 2.0,
) -> int:
    args = build_parser().parse_args(argv)
    name = args.name or (Path(args.from_raw).stem if args.from_raw else default_clip_name())
    hhtools_path, raw_path = resolve_output_paths(
        name=name,
        out=args.out,
        raw=args.raw,
        no_raw=args.no_raw,
        data_root=Path(args.data_root),
    )
    if args.from_raw:
        clip = load_raw_pico_clip(args.from_raw)
        clip = RecordedPicoClip(
            name=name,
            positions=clip.positions,
            quaternions_wxyz=clip.quaternions_wxyz,
            timestamps_ns=clip.timestamps_ns,
            poll_rate_hz=clip.poll_rate_hz,
            operator=args.operator or clip.operator,
        )
    else:
        stop_event = threading.Event()
        if install_signals:
            _install_stop_handler(stop_event)
        source = XRobotPollingSource(
            sdk,
            require_body=True,
            acquisition_plan=AcquisitionPlan.from_input(
                ("body",), {"body": {"pose": True}}
            ),
        )
        source.start()
        try:
            wait_before_record(float(args.delay), stop_event=stop_event)
            duration = float(args.duration)
            clip = record_pico_body(
                source,
                name=name,
                rate_hz=float(args.rate_hz),
                duration_s=duration if duration > 0 else None,
                wait_timeout_s=float(args.wait_timeout),
                stop_event=stop_event,
                operator=args.operator,
            )
            if install_signals:
                restore_default_signals()
            written_hhtools, written_raw = write_pico_outputs(
                clip,
                hhtools_path=hhtools_path,
                raw_path=raw_path,
            )
            print(f"HHTools NPZ: {written_hhtools}")
            if written_raw is not None:
                print(f"Raw PICO NPZ: {written_raw}")
            print(
                "Next: uv run hhtools web, drop the HHTools NPZ, select RP1, "
                "set Reference pose to smpl, save the calibration YAML."
            )
        finally:
            if install_signals:
                restore_default_signals()
            close_source(source, timeout_s=close_timeout_s)
        return 0

    written_hhtools, written_raw = write_pico_outputs(
        clip,
        hhtools_path=hhtools_path,
        raw_path=raw_path,
    )
    print(f"HHTools NPZ: {written_hhtools}")
    if written_raw is not None:
        print(f"Raw PICO NPZ: {written_raw}")
    print(
        "Next: uv run hhtools web, drop the HHTools NPZ, select RP1, "
        "set Reference pose to smpl, save the calibration YAML."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
