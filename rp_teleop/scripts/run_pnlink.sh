#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_DIR"

if [[ -f /opt/ros/humble/setup.bash ]]; then
  # ROS is optional and disabled by pnlink.yaml; source it only so a later
  # explicit ros.enabled=true run uses the system Humble Python path.
  # shellcheck disable=SC1091
  set +u
  source /opt/ros/humble/setup.bash
  set -u
fi

exec uv run --locked --extra gmr --extra dexpilot python -m rp_teleop \
  --config "$PROJECT_DIR/configs/teleop/pnlink.yaml" "$@"
