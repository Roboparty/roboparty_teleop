#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
config_path="${RP1_DEPLOY_CONFIG:-${project_root}/configs/rp1_deploy/teleop_ros2_28dof_recording.yaml}"
fastdds_profile="${FASTRTPS_DEFAULT_PROFILES_FILE:-${project_root}/configs/rp1_deploy/fastdds_profile.xml}"
ros_distro="${ROS_DISTRO:-humble}"
ros_setup="/opt/ros/${ros_distro}/setup.bash"

if [[ ! -f "${ros_setup}" ]]; then
  echo "ROS 2 setup not found: ${ros_setup}" >&2
  echo "RP1 deploy output requires Humble rclpy, std_msgs, and std_srvs." >&2
  exit 1
fi
unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
# shellcheck disable=SC1090
set +u
source "${ros_setup}"
set -u

export XR_SOURCE_MODE="${XR_SOURCE_MODE:-polling}"
export TELEOP_ASSETS="${TELEOP_ASSETS:-${project_root}/assets}"
export RP1_28DOF_ROBOT_XML="${RP1_28DOF_ROBOT_XML:-${TELEOP_ASSETS}/robots/rp1_description/mjcf/robot_28dof.teleop.xml}"
export RP1_28DOF_GMR_IK_CONFIG="${RP1_28DOF_GMR_IK_CONFIG:-${TELEOP_ASSETS}/gmr/xrobot_to_rp1_28dof.json}"
export RP1_28DOF_VISUALIZATION_CONFIG="${RP1_28DOF_VISUALIZATION_CONFIG:-${project_root}/configs/robots/rp1_28dof.yaml}"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
export RMW_FASTRTPS_USE_QOS_FROM_XML="${RMW_FASTRTPS_USE_QOS_FROM_XML:-1}"
export FASTRTPS_DEFAULT_PROFILES_FILE="${fastdds_profile}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"

# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

if [[ ! -f "${config_path}" ]]; then
  echo "RP1 deploy config not found: ${config_path}" >&2
  exit 1
fi
if [[ ! -f "${FASTRTPS_DEFAULT_PROFILES_FILE}" ]]; then
  echo "Fast DDS profile not found: ${FASTRTPS_DEFAULT_PROFILES_FILE}" >&2
  exit 1
fi

for required_path in "${RP1_28DOF_ROBOT_XML}" "${RP1_28DOF_GMR_IK_CONFIG}" "${RP1_28DOF_VISUALIZATION_CONFIG}"; do
  if [[ ! -e "${required_path}" ]]; then
    echo "Required path not found: ${required_path}" >&2
    exit 1
  fi
done

required_modules=(yaml numpy mujoco viser mjviser xrobotoolkit_sdk rclpy std_msgs.msg std_srvs.srv)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    if [[ "${module}" == "xrobotoolkit_sdk" ]]; then
      echo "xrobotoolkit_sdk is the Pico Pybind, not an uv package." >&2
      echo "Point TELEOP_PYTHON_SITE at the env that contains it, for example:" >&2
      echo "  TELEOP_PYTHON_SITE=\$HOME/miniconda3/envs/gmr/lib/python3.10/site-packages \\" >&2
      echo "    ./scripts/rp1_deploy/run_local_recording.sh" >&2
    fi
    exit 1
  fi
done

# Check recording interfaces only when enabled in the selected configuration.
"${teleop_python}" - "${config_path}" <<'PYTHON'
import sys
from unified_teleop.config import load_config

if load_config(sys.argv[1]).recording["enabled"]:
    try:
        from capture_recorder.srv import StartRecording, StopRecording
        from capture_recorder.msg import RecordingStatus
    except ImportError as exc:
        raise SystemExit(
            "Recording interfaces unavailable. Source the workstation's "
            "roboparty_capture install/teleop_interfaces/setup.bash before launching "
            f"teleop: {exc}"
        )
PYTHON

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${config_path}" \
  --teleop-python "${teleop_python}"

echo "Starting RP1 28-DoF deploy teleop with B/Y recording (with recording status panel)."
echo "Config: ${config_path}"
echo "Topic: /tracking/current_reference  (35-D, RELIABLE KEEP_LAST 21, 50 Hz)"
echo "ROS_DOMAIN_ID=${ROS_DOMAIN_ID}  ROS_LOCALHOST_ONLY=${ROS_LOCALHOST_ONLY}"
echo "Do not also run start_rp1_motion_tracking_teleop_local.sh on this PC."
echo "Start: ros2 service call /start_teleop std_srvs/srv/Trigger '{}'"
echo "Stop:  ros2 service call /stop_teleop std_srvs/srv/Trigger '{}'"
echo "PICO: right primary rising = start; left primary rising = stop."
echo "PICO recording: right B = start; left Y = stop and save (when recording.enabled)."
echo "Viewer and recording status: http://localhost:8080"
exec "${teleop_python}" -m unified_teleop \
  --config "${config_path}" --check-sdk --run
