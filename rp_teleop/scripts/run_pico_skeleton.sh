#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "${project_root}"

# ROS Humble exposes its Python 3.10 packages through PYTHONPATH.
set +u
source /opt/ros/humble/setup.bash
set -u
export PYTHONNOUSERSITE=1

# Keep the separately installed XRobot SDK when uv updates dependencies.
exec uv run --locked --inexact --extra gmr --extra dexpilot python -m rp_teleop \
  --config "${project_root}/configs/teleop/pico_skeleton.yaml" "$@"
