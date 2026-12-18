#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "${project_root}"

source "$project_root/scripts/ros_environment.sh"
rp_source_teleop_ros "$project_root" "$@"

# Keep the separately installed XRobot SDK when uv updates dependencies.
exec uv run --locked --inexact --extra gmr --extra dexpilot python -m rp_teleop \
  --config "${project_root}/configs/teleop/pico_skeleton.yaml" "$@"
