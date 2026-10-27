#!/usr/bin/env bash
set -euo pipefail

# DJ06, target publishing and robot recording are opt-in: --dj06, --publish, --recording.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_DIR"

source "$SCRIPT_DIR/ros_environment.sh"
rp_source_ros "$PROJECT_DIR"

# Preserve separately installed device SDKs when switching between PN and PICO.
exec uv run --locked --inexact --extra pn --extra dexpilot python -m rp_teleop \
  --config "$PROJECT_DIR/configs/teleop/pnlink.yaml" "$@"
