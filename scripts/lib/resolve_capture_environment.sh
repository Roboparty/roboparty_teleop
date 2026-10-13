# shellcheck shell=bash
# Load workstation recording interfaces only when the selected config enables them.
resolve_capture_environment() {
  local capture_python="$1" capture_config="$2" capture_project_root="$3"
  local capture_enabled capture_setup capture_status=0 capture_nounset=false
  capture_enabled="$("${capture_python}" - "${capture_config}" <<'PYTHON'
import sys
from unified_teleop.config import load_config
print("true" if load_config(sys.argv[1]).recording["enabled"] else "false")
PYTHON
  )" || return 1
  [[ "${capture_enabled}" == "true" ]] || return 0

  if [[ -n "${CAPTURE_SETUP:-}" ]]; then
    capture_setup="${CAPTURE_SETUP}"
  elif _capture_interfaces_available "${capture_python}" >/dev/null 2>&1; then
    echo "Capture interfaces: already available in ${capture_python}"
    return 0
  else
    capture_setup="${capture_project_root}/../roboparty_capture/install/teleop_interfaces/setup.bash"
  fi
  if [[ ! -f "${capture_setup}" ]]; then
    echo "Capture interface setup not found: ${capture_setup}" >&2
    echo "Set CAPTURE_SETUP to the workstation's capture setup.bash, or use --no-capture with run_local_full.sh." >&2
    echo "Build instructions: ${capture_project_root}/docs/rp1_recording_sop_zh.md" >&2
    return 1
  fi
  echo "Loading capture interfaces: ${capture_setup}"
  [[ $- == *u* ]] && capture_nounset=true
  unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
  set +u
  # shellcheck disable=SC1090
  source "${capture_setup}" || capture_status=$?
  if [[ "${capture_nounset}" == "true" ]]; then
    set -u
  fi
  if [[ "${capture_status}" != 0 ]]; then
    echo "Failed to source capture setup: ${capture_setup}" >&2
    return "${capture_status}"
  fi
  if ! _capture_interfaces_available "${capture_python}"; then
    echo "Capture interfaces unavailable after loading ${capture_setup}." >&2
    echo "Use interfaces built for this workstation's architecture, ROS distribution and Python interpreter (${capture_python})." >&2
    return 1
  fi
  echo "Capture interfaces ready (StartRecording, StopRecording, RecordingStatus)."
}

_capture_interfaces_available() {
  "$1" -c '
from capture_recorder.srv import StartRecording, StopRecording
from capture_recorder.msg import RecordingStatus
from rclpy.type_support import check_for_type_support
for interface in (StartRecording, StopRecording, RecordingStatus):
    check_for_type_support(interface)
'
}
