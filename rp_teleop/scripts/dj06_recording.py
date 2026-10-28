"""Standalone DJ06 recording controls without motion capture or robot outputs."""

import argparse
from pathlib import Path
import queue
import threading

import yaml

from rp_teleop.control.dj06 import dj06_worker
from rp_teleop.recording.client import RecordingClient
from rp_teleop.recording.config import recording_settings


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-recording", action="store_true",
                        help="print DJ06 events only, without connecting to ROS")
    args = parser.parse_args()
    with (root / "configs/controls/dj06.yaml").open() as stream:
        config = yaml.safe_load(stream)
    with (root / "configs/recording/rp1.yaml").open() as stream:
        settings = recording_settings(yaml.safe_load(stream))
    client = None if args.no_recording else RecordingClient(settings)
    stop = threading.Event()
    events = queue.Queue(maxsize=256)
    worker = threading.Thread(target=dj06_worker, args=(config, events, stop), daemon=True)
    print("[dj06-only] No motion capture or robot target publishing.", flush=True)
    print("[dj06-only] RIGHT: start recording; LEFT: stop and save. "
          "Wait for saved before Ctrl+C; exiting does not stop recording.", flush=True)
    if client is None:
        print("[dj06-only] Event test only; recording disabled.", flush=True)
    try:
        if client:
            client.start()
        worker.start()
        while worker.is_alive() and not stop.is_set():
            try:
                event = events.get(timeout=0.2)
            except queue.Empty:
                continue
            if client and event.action in ("RECORD_START", "RECORD_STOP"):
                method = (client.start_recording if event.action == "RECORD_START"
                          else client.stop_recording)
                accepted = method()
                print(f"[dj06-only] {event.action}: "
                      f"{'request queued' if accepted else 'request ignored'}; "
                      f"{client.snapshot()}", flush=True)
            else:
                print(f"[dj06-only] {event.action}: event only, no action", flush=True)
        print("[dj06-only] Input stopped; check device connection and permissions.", flush=True)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(timeout=2)
        if client:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
