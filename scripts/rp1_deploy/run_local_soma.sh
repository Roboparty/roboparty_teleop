#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if (( $# > 1 )) || [[ $# -eq 1 && "$1" != --check ]]; then
  echo "Usage: $0 [--check]" >&2
  exit 2
fi
config_path="${RP1_DEPLOY_CONFIG:-${project_root}/configs/rp1_deploy/teleop_ros2_soma_28dof.yaml}"
fastdds_profile="${FASTRTPS_DEFAULT_PROFILES_FILE:-${project_root}/configs/rp1_deploy/fastdds_profile.xml}"
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/source_ros.sh" required

export XR_SOURCE_MODE="${XR_SOURCE_MODE:-polling}"
export TELEOP_ASSETS="${TELEOP_ASSETS:-${project_root}/assets}"
export RP1_28DOF_ROBOT_XML="${RP1_28DOF_ROBOT_XML:-${TELEOP_ASSETS}/robots/rp1_description/mjcf/robot_28dof.teleop.xml}"
export RP1_28DOF_VISUALIZATION_CONFIG="${RP1_28DOF_VISUALIZATION_CONFIG:-${project_root}/configs/robots/rp1_28dof.yaml}"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
export RMW_FASTRTPS_USE_QOS_FROM_XML="${RMW_FASTRTPS_USE_QOS_FROM_XML:-1}"
export FASTRTPS_DEFAULT_PROFILES_FILE="${fastdds_profile}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
if [[ "${ROS_DISTRO}" != jazzy ]]; then
  export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
fi

# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

if [[ -z "${HHTOOLS_PYTHON:-}" ]]; then
  for default_hhtools in \
    "${project_root}/../human-humanoid-tools/.venv/bin/python"
  do
    if [[ -x "${default_hhtools}" ]]; then
      HHTOOLS_PYTHON="${default_hhtools}"
      break
    fi
  done
fi
if [[ -z "${HHTOOLS_PYTHON:-}" ]]; then
  echo "HHTOOLS_PYTHON is not set." >&2
  echo "Point it at the Python 3.12 interpreter that can import hhtools." >&2
  exit 1
fi
export HHTOOLS_PYTHON

if [[ -z "${RP1_SOMA_CALIBRATION:-}" ]]; then
  RP1_SOMA_CALIBRATION="${project_root}/configs/soma/rp1_28dof_retarget_calibration_smpl.yaml"
fi
export RP1_SOMA_CALIBRATION

if [[ ! -f "${config_path}" ]]; then
  echo "RP1 deploy SOMA config not found: ${config_path}" >&2
  exit 1
fi
if [[ ! -f "${FASTRTPS_DEFAULT_PROFILES_FILE}" ]]; then
  echo "Fast DDS profile not found: ${FASTRTPS_DEFAULT_PROFILES_FILE}" >&2
  exit 1
fi

for required_path in "${RP1_28DOF_ROBOT_XML}" "${RP1_28DOF_VISUALIZATION_CONFIG}" "${RP1_SOMA_CALIBRATION}"; do
  if [[ ! -e "${required_path}" ]]; then
    echo "Required path not found: ${required_path}" >&2
    exit 1
  fi
done
if [[ ! -x "${HHTOOLS_PYTHON}" && "${HHTOOLS_PYTHON}" != "python" && "${HHTOOLS_PYTHON}" != "python3" ]]; then
  echo "HHTools python interpreter not found: ${HHTOOLS_PYTHON}" >&2
  exit 1
fi

required_modules=(yaml numpy mujoco viser mjviser xrobotoolkit_sdk rclpy std_msgs.msg std_srvs.srv)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    if [[ "${module}" == "xrobotoolkit_sdk" ]]; then
      echo "Build the XRoboToolkit SDK for ${teleop_python} as described in README.md," >&2
      echo "or point TELEOP_PYTHON_SITE to SDK site-packages built for that interpreter." >&2
    fi
    exit 1
  fi
done

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${config_path}" \
  --teleop-python "${teleop_python}"

if [[ "${1:-}" == --check ]]; then
  echo "RP1 deploy SOMA preflight passed with ROS 2 ${ROS_DISTRO}." >&2
  exec "${teleop_python}" -m roboparty_teleop --config "${config_path}" --check-sdk
fi

echo "Starting RP1 28-DoF SOMA deploy teleop for rp1_deploy_new inference."
echo "Config: ${config_path}"
echo "HHTools python: ${HHTOOLS_PYTHON}"
echo "Calibration: ${RP1_SOMA_CALIBRATION}"
echo "Topic: /tracking/current_reference  (35-D, RELIABLE KEEP_LAST 21, 50 Hz)"
echo "ROS_DISTRO=${ROS_DISTRO}  ROS_DOMAIN_ID=${ROS_DOMAIN_ID}"
echo "Do not also run start_rp1_motion_tracking_teleop_local.sh on this PC."
echo "Do not also run ./scripts/rp1_deploy/run_local.sh on this PC."
echo "Start: ros2 service call /start_teleop std_srvs/srv/Trigger '{}'"
echo "Stop:  ros2 service call /stop_teleop std_srvs/srv/Trigger '{}'"
echo "PICO: right A = start; left X = stop."
echo "Keyboard: A = start, X = stop. Works even when the pads send no data."
echo "The stand pose is sent until you press A. Without new data for 200 ms the reference returns to stand; press A again after the data is back."
echo "Viewer: http://localhost:8080"
exec "${teleop_python}" -m roboparty_teleop \
  --config "${config_path}" --check-sdk --run
