#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != ufo ) ]]; then
  echo "Usage: $0 [ufo]" >&2
  exit 1
fi
if [[ "${1:-}" == ufo ]]; then
  exec "${project_root}/scripts/rp1_deploy/ufo.sh"
fi
teleop_config="${TELEOP_CONFIG:-${project_root}/configs/teleop_ros2.yaml}"
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/source_ros.sh" required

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

required_modules=(yaml numpy mujoco viser mjviser xrobotoolkit_sdk rclpy std_msgs.msg)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    exit 1
  fi
done

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${teleop_config}" \
  --teleop-python "${teleop_python}"

echo "Starting RP1 ROS 2 teleop with ${teleop_config}. Viewer, if enabled: http://localhost:8080."
echo "Except with the UFO profile, output is locked until you press A. Right A or terminal A=start/resume; left X or terminal X=stop. Ctrl-C=exit."
echo "Until then, a config with deploy sends the stand pose; other configs send nothing."
echo "Retarget health: green <100 ms, amber 100-200 ms, red/stopped >=200 ms; press A again after the data is back."
exec "${teleop_python}" -m roboparty_teleop \
  --config "${teleop_config}" --check-sdk --run
