#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_DIR"

source "$SCRIPT_DIR/ros_environment.sh"
capture_mode=required
for argument in "$@"; do
  if [[ "$argument" == --no-recording ]]; then capture_mode=disabled; fi
done
rp_source_ros "$PROJECT_DIR" "$capture_mode"

exec uv run --locked --inexact python "$SCRIPT_DIR/dj06_recording.py" "$@"
