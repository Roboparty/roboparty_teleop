#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ros_setup="/opt/ros/${ROS_DISTRO:-humble}/setup.bash"
if [[ ! -f "${ros_setup}" ]]; then
  echo "ROS 2 setup not found: ${ros_setup}" >&2
  exit 1
fi
unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
set +u
# shellcheck disable=SC1090
source "${ros_setup}"
set -u
export PYTHONNOUSERSITE=1
export PYTHONPATH="${project_root}${PYTHONPATH:+:${PYTHONPATH}}"
exec "${project_root}/.venv/bin/python" -m dexhand "$@"
