"""Command-line client: ``python -m roboparty_teleop.control <cmd> [key=value ...]``.

Examples::

    python -m roboparty_teleop.control status
    python -m roboparty_teleop.control publish enabled=true
    python -m roboparty_teleop.control follow
    python -m roboparty_teleop.control pn action=calibrate
    python -m roboparty_teleop.control watch        # print status/event stream
"""

from __future__ import annotations

import argparse
import json
import sys

from . import protocol as P


def _parse_value(text: str):
    lowered = text.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        return json.loads(text)
    except ValueError:
        return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m roboparty_teleop.control")
    parser.add_argument("cmd", choices=[*P.COMMANDS, "watch"])
    parser.add_argument("args", nargs="*", help="key=value arguments")
    parser.add_argument("--endpoint", default=P.DEFAULT_COMMAND_ENDPOINT)
    parser.add_argument("--status-endpoint", default=P.DEFAULT_STATUS_ENDPOINT)
    parser.add_argument("--timeout", type=float, default=2.0)
    options = parser.parse_args(argv)

    if options.cmd == "watch":
        import zmq

        sock = zmq.Context.instance().socket(zmq.SUB)
        sock.setsockopt(zmq.SUBSCRIBE, b"")
        sock.connect(options.status_endpoint)
        try:
            while True:
                topic, payload = sock.recv_multipart()
                print(topic.decode(), payload.decode(), flush=True)
        except KeyboardInterrupt:
            return 0
        finally:
            sock.close(0)

    args = {}
    for item in options.args:
        key, sep, value = item.partition("=")
        if not sep:
            parser.error(f"argument {item!r} is not key=value")
        args[key] = _parse_value(value)
    from .client import ControlClient

    with ControlClient(options.endpoint, timeout_s=options.timeout) as client:
        reply = client.call(options.cmd, args)
    print(json.dumps(reply, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if reply.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
