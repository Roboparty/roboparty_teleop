#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
check_only=false
for option in "$@"; do
  case "${option}" in
    --check) check_only=true ;;
    --help|-h) echo "Usage: $0 [--check]"; exit 0 ;;
    *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
  esac
done

local_config="${XDG_CONFIG_HOME:-$HOME/.config}/roboparty/ufo.env"
if [[ -f "${local_config}" ]]; then
  # shellcheck disable=SC1090
  source "${local_config}"
fi
config_path="${project_root}/configs/teleop_ufo.yaml"
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/source_ros.sh" required

export XR_SOURCE_MODE="${XR_SOURCE_MODE:-polling}"
export TELEOP_ASSETS="${TELEOP_ASSETS:-${project_root}/assets}"
export RP1_ROBOT_XML="${RP1_ROBOT_XML:-${TELEOP_ASSETS}/robots/rp1_description/mjcf/robot_24dof.teleop.xml}"
export RP1_VISUALIZATION_CONFIG="${RP1_VISUALIZATION_CONFIG:-${project_root}/configs/robots/rp1_24dof.yaml}"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

# The UFO robot side reads across machines. The rp1_deploy Fast DDS profile is
# not applied: with QoS from XML it would turn /ufo/pico_control BEST_EFFORT.
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-42}"
export ROS_LOCALHOST_ONLY=0

# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

if [[ ! -f "${config_path}" ]]; then
  echo "UFO config not found: ${config_path}" >&2
  exit 1
fi
for required_env in RP1_HUMAN_HEIGHT UFO_BACKWARD_ONNX; do
  if [[ -z "${!required_env:-}" ]]; then
    echo "${required_env} is not set." >&2
    echo "Set it in ${local_config} as described in docs/ufo_teleop.md." >&2
    exit 1
  fi
done

for required_path in "${RP1_ROBOT_XML}" "${RP1_VISUALIZATION_CONFIG}" "${UFO_BACKWARD_ONNX}"; do
  if [[ ! -e "${required_path}" ]]; then
    echo "Required path not found: ${required_path}" >&2
    exit 1
  fi
done

required_modules=(yaml numpy mujoco viser mjviser xrobotoolkit_sdk rclpy std_msgs.msg onnxruntime)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    if [[ "${module}" == "xrobotoolkit_sdk" ]]; then
      echo "Build the XRoboToolkit SDK for ${teleop_python} as described in README.md," >&2
      echo "or point TELEOP_PYTHON_SITE to SDK site-packages built for that interpreter." >&2
    elif [[ "${module}" == "onnxruntime" ]]; then
      echo "Install it with: uv sync --locked --extra gmr --extra viewer --extra ufo" >&2
    fi
    exit 1
  fi
done

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${config_path}" \
  --teleop-python "${teleop_python}"

if [[ "${check_only}" == true ]]; then
  echo "UFO preflight passed with ROS 2 ${ROS_DISTRO}." >&2
  exec "${teleop_python}" -m roboparty_teleop --config "${config_path}" --check-sdk
fi

if [[ -n "${UFO_CLOCK_SERVICE:-}" ]]; then
  systemctl --user start "${UFO_CLOCK_SERVICE}"
  systemctl --user is-active --quiet "${UFO_CLOCK_SERVICE}"
fi
if [[ -n "${UFO_PICO_SERVICE:-}" ]] &&
   ! pgrep -f '(^|/)RoboticsServiceProcess([[:space:]]|$)' >/dev/null; then
  if [[ ! -f "${UFO_PICO_SERVICE}" ]]; then
    echo "PICO service launcher not found: ${UFO_PICO_SERVICE}" >&2
    exit 1
  fi
  pico_log="${XDG_RUNTIME_DIR:-/tmp}/roboparty-pico.log"
  nohup env -u LD_LIBRARY_PATH -u PYTHONPATH bash "${UFO_PICO_SERVICE}" >"${pico_log}" 2>&1 </dev/null &
  sleep 1
  if ! pgrep -f '(^|/)RoboticsServiceProcess([[:space:]]|$)' >/dev/null; then
    echo "PICO service failed to start; see ${pico_log}" >&2
    exit 1
  fi
fi

echo "Starting RP1 24-DoF UFO teleop."
echo "Config: ${config_path}"
echo "Topic: /ufo/live_z  (256-D latent, BEST_EFFORT KEEP_LAST 1)"
echo "Topic: /ufo/pico_control  (PICO buttons, RELIABLE KEEP_LAST 10)"
echo "ROS_DISTRO=${ROS_DISTRO}  ROS_DOMAIN_ID=${ROS_DOMAIN_ID}  height=${RP1_HUMAN_HEIGHT} m"
echo "Do not also start WBC teleop on this PC."
echo "Connect and calibrate PICO before Y reset."
echo "Output is not locked; references are sent as soon as data is valid. PICO buttons control the robot policy."
echo "Keyboard: X = stop reference, A = resume."
echo "Without new data for 200 ms the reference stops; press A again after the data is back."
echo "Viewer: http://localhost:8080"
exec "${teleop_python}" -m roboparty_teleop \
  --config "${config_path}" --check-sdk --run
