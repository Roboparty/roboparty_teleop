"""Run the read-only stage-one preview."""

import argparse
from dataclasses import replace
import signal

from .config import PreviewConfig
from .runtime.session import TeleopSession


def main():
    parser = argparse.ArgumentParser(description="RP1 body and rphand target preview")
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--host")
    args = parser.parse_args()
    config = PreviewConfig.load(args.config)
    if args.host is not None:
        config = replace(config, host=args.host)
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error("--port must be in [1, 65535]")
        config = replace(config, port=args.port)
    session = TeleopSession(config)
    previous = {sig: signal.signal(sig, lambda *_: session.request_stop())
                for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        session.run()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
