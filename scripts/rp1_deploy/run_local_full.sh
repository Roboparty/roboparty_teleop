#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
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
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
export XR_SOURCE_MODE="${XR_SOURCE_MODE:-polling}"
export RP1_SOMA_CALIBRATION="${RP1_SOMA_CALIBRATION:-${project_root}/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml}"
if [[ -z "${HHTOOLS_PYTHON:-}" && -x "${project_root}/../human-humanoid-tools/.venv/bin/python" ]]; then
  export HHTOOLS_PYTHON="${project_root}/../human-humanoid-tools/.venv/bin/python"
fi
exec "${project_root}/.venv/bin/python" "${project_root}/scripts/rp1_deploy/local_full.py" "$@"
