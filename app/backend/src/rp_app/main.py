"""CLI entrypoint for launching the RoboParty data collection web backend."""

from __future__ import annotations

import argparse
from pathlib import Path
import uvicorn

from .config import load_config
from .gateway.app import create_app


def cli() -> None:
    parser = argparse.ArgumentParser(description="RoboParty Capture App Backend")
    parser.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: 8090)")
    parser.add_argument("--mock", action="store_true", help="Run with hardware-free B3/B4 mock adapters")
    parser.add_argument("--allow-lan", action="store_true", help="Allow LAN clients (single operator lease still applies)")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override runtime data directory")
    args = parser.parse_args()

    cfg = load_config(
        mock_mode=True if args.mock else None,
        host=args.host,
        port=args.port,
        allow_lan=True if args.allow_lan else None,
        data_dir=args.data_dir,
    )
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    cli()
