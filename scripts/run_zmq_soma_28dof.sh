#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
config_path="${project_root}/configs/teleop_zmq_soma_28dof.yaml"

export XR_SOURCE_MODE="${XR_SOURCE_MODE:-polling}"
export TELEOP_ASSETS="${TELEOP_ASSETS:-${project_root}/assets}"
export RP1_28DOF_ROBOT_XML="${RP1_28DOF_ROBOT_XML:-${TELEOP_ASSETS}/robots/rp1_description/mjcf/robot_28dof.teleop.xml}"
export RP1_28DOF_VISUALIZATION_CONFIG="${RP1_28DOF_VISUALIZATION_CONFIG:-${project_root}/configs/robots/rp1_28dof.yaml}"
export RP1_ZMQ_ENDPOINT="${RP1_ZMQ_ENDPOINT:-tcp://*:28701}"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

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

required_modules=(yaml numpy zmq mujoco viser mjviser xrobotoolkit_sdk)
for module in "${required_modules[@]}"; do
  if ! "${teleop_python}" -c "import ${module}" >/dev/null 2>&1; then
    echo "Missing Python module '${module}' in ${teleop_python}" >&2
    exit 1
  fi
done

"${teleop_python}" "${project_root}/scripts/preflight_body_retarget.py" \
  --config "${config_path}" \
  --teleop-python "${teleop_python}"

echo "Starting RP1 28-DoF SOMA/HHTools ZMQ teleop at ${RP1_ZMQ_ENDPOINT}. Viewer: http://localhost:8080."
echo "HHTools python: ${HHTOOLS_PYTHON}"
echo "Calibration: ${RP1_SOMA_CALIBRATION}"
echo "Output is locked until you press A. Right A or terminal A=start/resume; left X or terminal X=stop. Ctrl-C=exit."
echo "Retarget health: green <100 ms, amber 100-200 ms, red/stopped >=200 ms; press A again after the data is back."
exec "${teleop_python}" -m roboparty_teleop \
  --config "${config_path}" --check-sdk --run
