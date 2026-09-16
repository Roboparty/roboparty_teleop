#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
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
export RP1_ROBOT_XML="${RP1_ROBOT_XML:-${TELEOP_ASSETS}/robots/rp1_description/mjcf/robot_24dof.teleop.xml}"
export RP1_GMR_IK_CONFIG="${RP1_GMR_IK_CONFIG:-${TELEOP_ASSETS}/gmr/xrobot_to_rp1_24dof.json}"
export RP1_VISUALIZATION_CONFIG="${RP1_VISUALIZATION_CONFIG:-${project_root}/configs/robots/rp1_24dof.yaml}"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

# Official YanjieZe/GMR plus viewer extras live in the repo .venv.
# ROS 2 packages still come from setup.bash / system site-packages.
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

for required_path in "${RP1_ROBOT_XML}" "${RP1_GMR_IK_CONFIG}" "${RP1_VISUALIZATION_CONFIG}"; do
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
  --config "${project_root}/configs/teleop_ros2.yaml" \
  --teleop-python "${teleop_python}"

echo "Starting RP1 body-only ROS 2 teleop. Viewer: http://localhost:8080."
echo "Retarget health: green <100 ms, amber 100-200 ms, red/stopped >=200 ms. Left X=stop output; right A=resume/re-arm. Ctrl-C=exit."
exec "${teleop_python}" -m unified_teleop \
  --config "${project_root}/configs/teleop_ros2.yaml" --check-sdk --run
