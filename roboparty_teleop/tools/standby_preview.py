"""Read-only model preview: no SDK, robot publishers or control endpoints."""

import argparse
from dataclasses import replace
import signal
import threading

from ..visualization import load_robot_visualization_config
from ..visualization.mjviser import MjviserBackend


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    config = load_robot_visualization_config(args.config)
    viewer = MjviserBackend(replace(config, port=args.port))
    try:
        viewer.set_status("Standby model only — no live PICO input")
        print(f"RP1 preview: http://127.0.0.1:{viewer.server.get_port()}", flush=True)
        stop.wait()
    finally:
        viewer.close()


if __name__ == "__main__":
    main()
