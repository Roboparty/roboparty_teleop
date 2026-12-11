#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
config_path="${PICO_TOPICS_CONFIG:-${project_root}/configs/teleop_pico.yaml}"
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/source_ros.sh" required

export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

# Pico-only path does not import GMR.
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

if [[ ! -f "${config_path}" ]]; then
  echo "Pico teleop config not found: ${config_path}" >&2
  exit 1
fi

required_modules=(numpy yaml xrobotoolkit_sdk rclpy geometry_msgs.msg sensor_msgs.msg std_msgs.msg viser)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    exit 1
  fi
done

echo "Starting Pico-only roboparty_teleop from ${config_path}"
echo "Topics: /pico/body/poses /pico/hand/{left,right}/{poses,active} /pico/controller/{left,right}/{pose,joy}"
echo "In-process viewer: http://localhost:8080  (no MJCF, no GMR, viser does not subscribe to DDS)"
exec "${teleop_python}" -m roboparty_teleop --config "${config_path}" --run "$@"
