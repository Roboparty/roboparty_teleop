#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != ufo ) ]]; then
  echo "Usage: $0 [ufo]" >&2
  exit 1
fi
ufo_profile=false
if [[ "${1:-}" == ufo ]]; then
  ufo_profile=true
  local_config="${XDG_CONFIG_HOME:-$HOME/.config}/roboparty/ufo.env"
  if [[ -f "$local_config" ]]; then
    source "$local_config"
  fi
  export TELEOP_CONFIG="${project_root}/configs/teleop_ufo.yaml"
  export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-42}"
  export ROS_LOCALHOST_ONLY=0
fi
teleop_config="${TELEOP_CONFIG:-${project_root}/configs/teleop_ros2.yaml}"
ros_distro="${ROS_DISTRO:-humble}"
ros_setup="${ROS_SETUP:-/opt/ros/${ros_distro}/setup.bash}"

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

if "$ufo_profile"; then
  if [[ -n "${UFO_CLOCK_SERVICE:-}" ]]; then
    systemctl --user start "$UFO_CLOCK_SERVICE"
    systemctl --user is-active --quiet "$UFO_CLOCK_SERVICE"
  fi
  if [[ -n "${UFO_PICO_SERVICE:-}" ]] &&
     ! pgrep -f '(^|/)RoboticsServiceProcess([[:space:]]|$)' >/dev/null; then
    if [[ ! -f "$UFO_PICO_SERVICE" ]]; then
      echo "PICO service launcher not found: $UFO_PICO_SERVICE" >&2
      exit 1
    fi
    pico_log="${XDG_RUNTIME_DIR:-/tmp}/roboparty-pico.log"
    nohup env -u LD_LIBRARY_PATH -u PYTHONPATH bash "$UFO_PICO_SERVICE" >"$pico_log" 2>&1 </dev/null &
    sleep 1
    if ! pgrep -f '(^|/)RoboticsServiceProcess([[:space:]]|$)' >/dev/null; then
      echo "PICO service failed to start; see $pico_log" >&2
      exit 1
    fi
  fi
  echo "UFO: ROS domain ${ROS_DOMAIN_ID}; height ${RP1_HUMAN_HEIGHT:-unset} m. Connect and calibrate PICO before Y reset."
fi

echo "Starting RP1 ROS 2 teleop with ${teleop_config}. Viewer: http://localhost:8080."
echo "Retarget health: green <100 ms, amber 100-200 ms, red/stopped >=200 ms. Web/terminal X=stop reference; A=resume/re-arm. PICO policy buttons follow the selected profile. Ctrl-C=exit."
exec "${teleop_python}" -m unified_teleop \
  --config "${teleop_config}" --check-sdk --run
