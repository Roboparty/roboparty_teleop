"""CLI entrypoint: `rp-app [options]` runs the web backend; `rp-app auth ...` manages its login sessions."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from . import auth_cli
from .config import load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rp-app", description="RoboParty Capture App Backend")
    parser.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: 8090)")
    parser.add_argument("--mock", action="store_true", default=None, help="Run with hardware-free B3/B4 mock adapters")
    parser.add_argument("--allow-lan", action="store_true", default=None, help="Allow LAN clients (single operator lease still applies)")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override runtime data directory")
    commands = parser.add_subparsers(dest="command", metavar="{auth}")
    auth_cli.add_parser(commands)
    return parser


def serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .gateway.app import create_app

    cfg = load_config(
        mock_mode=args.mock,
        host=args.host,
        port=args.port,
        allow_lan=args.allow_lan,
        data_dir=args.data_dir,
    )
    uvicorn.run(create_app(cfg), host=cfg.host, port=cfg.port, log_level="info")


def cli(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "auth":
        raise SystemExit(auth_cli.run(args))
    serve(args)


if __name__ == "__main__":
    cli()
