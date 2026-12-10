"""Run model preview or live teleoperation from an explicit configuration."""

import argparse
from dataclasses import replace
import signal

from .runtime.session import TeleopSession


def main():
    parser = argparse.ArgumentParser(description="RP1 body and rphand target preview")
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--host")
    parser.add_argument("--dj06", action=argparse.BooleanOptionalAction, default=False,
                        help="enable DJ06 input (default: disabled)")
    parser.add_argument("--gamepad", action=argparse.BooleanOptionalAction, default=False,
                        help="enable Linux gamepad input (default: disabled)")
    parser.add_argument("--publish", action=argparse.BooleanOptionalAction, default=False,
                        help="start with E enabled; publishing is still toggled by E (default: disabled)")
    parser.add_argument("--recording", action=argparse.BooleanOptionalAction, default=False,
                        help="enable robot recording controls; does not start recording (default: disabled)")
    parser.add_argument("--hardware-gate", action=argparse.BooleanOptionalAction, default=False,
                        help="start with external hardware controls locked until unlocked via stdin (default: disabled)")
    args = parser.parse_args()
    session = TeleopSession.from_config(args.config, dj06_enabled=args.dj06,
                                       gamepad_enabled=args.gamepad,
                                       initial_e=args.publish, recording_enabled=args.recording,
                                       hardware_gate=args.hardware_gate)
    config = session.config
    if args.host is not None:
        config = replace(config, host=args.host)
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error("--port must be in [1, 65535]")
        config = replace(config, port=args.port)
    session.config = config
    session.observer.config = config
    if session.live is not None:
        session.live.config = replace(session.live.config, preview=config)
    previous = {sig: signal.signal(sig, lambda *_: session.request_stop())
                for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        session.run()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
