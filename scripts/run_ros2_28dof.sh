#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
config_path="${project_root}/configs/teleop_ros2_28dof.yaml"
ros_distro="${ROS_DISTRO:-humble}"
ros_setup="/opt/ros/${ros_distro}/setup.bash"

if [[ ! -f "${ros_setup}" ]]; then
  echo "ROS 2 setup not found: ${ros_setup}" >&2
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

# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

for required_path in "${RP1_28DOF_ROBOT_XML}" "${RP1_28DOF_GMR_IK_CONFIG}" "${RP1_28DOF_VISUALIZATION_CONFIG}"; do
  if [[ ! -e "${required_path}" ]]; then
    echo "Required path not found: ${required_path}" >&2
    exit 1
  fi
done

required_modules=(yaml numpy mujoco viser mjviser xrobotoolkit_sdk rclpy std_msgs.msg)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    exit 1
  fi
done

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${config_path}" \
  --teleop-python "${teleop_python}"

echo "Starting RP1 28-DoF GMR ROS 2 teleop. Viewer: http://localhost:8080."
exec "${teleop_python}" -m unified_teleop \
  --config "${config_path}" --check-sdk --run
