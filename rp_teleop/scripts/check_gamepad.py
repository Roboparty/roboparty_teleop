"""Print gamepad buttons and mapped events without ROS or robot outputs."""

import argparse
import math
from pathlib import Path
import queue
import threading
import time

import yaml

from rp_teleop.contracts.frames import PN_COMMANDS
from rp_teleop.control.gamepad import gamepad_settings, gamepad_worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1]
                        / "configs/controls/gamepad.yaml")
    parser.add_argument("--seconds", type=float, help="exit after this many seconds")
    args = parser.parse_args()
    if args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0):
        parser.error("--seconds must be finite and positive")
    with args.config.open() as stream:
        config = gamepad_settings(yaml.safe_load(stream),
                                  {"A", "X", "E", "STOP", "RECORD_START", "RECORD_STOP", *PN_COMMANDS})
    if not config["address"].strip():
        parser.error("gamepad.address is required")
    stop, events = threading.Event(), queue.Queue(maxsize=256)
    worker = threading.Thread(target=gamepad_worker, args=(config, events, stop),
                              kwargs={"grab": False, "report_unmapped": True}, daemon=True)
    print("[gamepad-check] Event test only; no ROS, motion capture or recording. Ctrl+C to exit.", flush=True)
    deadline = None if args.seconds is None else time.monotonic() + args.seconds
    try:
        worker.start()
        while worker.is_alive() and not stop.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                return 0
            try:
                events.get(timeout=0.1)
            except queue.Empty:
                pass
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()
        worker.join(timeout=2)


if __name__ == "__main__":
    raise SystemExit(main())
