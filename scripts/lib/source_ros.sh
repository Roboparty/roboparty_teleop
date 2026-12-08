# shellcheck shell=bash
# Source with "optional" for launchers that can run without ROS.
_teleop_source_ros() {
  local requirement="$1"
  local distro="${ROS_DISTRO:-}"
  local setup

  if [[ -z "${distro}" ]]; then
    if [[ -f /opt/ros/humble/setup.bash && -f /opt/ros/jazzy/setup.bash ]]; then
      local python="${ROBOPARTY_TELEOP_PYTHON:-${UNIFIED_TELEOP_PYTHON:-${project_root}/.venv/bin/python}}"
      local version
      [[ -x "${python}" ]] || python=/usr/bin/python3
      version="$("${python}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')" || return 1
      case "${version}" in
        3.10) distro=humble ;;
        3.12) distro=jazzy ;;
      esac
    elif [[ -f /opt/ros/humble/setup.bash ]]; then
      distro=humble
    elif [[ -f /opt/ros/jazzy/setup.bash ]]; then
      distro=jazzy
    fi
  fi

  setup="${ROS_SETUP:-/opt/ros/${distro}/setup.bash}"
  if [[ ! -f "${setup}" ]]; then
    [[ "${requirement}" == optional ]] && return 0
    if [[ -n "${distro}" || -n "${ROS_SETUP:-}" ]]; then
      echo "ROS 2 setup not found: ${setup}" >&2
    else
      echo "Could not select ROS 2. Install Humble (Python 3.10) or Jazzy (Python 3.12), or set ROS_DISTRO to the installed distribution." >&2
    fi
    return 1
  fi

  unset AMENT_CURRENT_PREFIX COLCON_CURRENT_PREFIX
  local shell_flags="$-"
  local setup_status=0
  set +u
  # shellcheck disable=SC1090
  source "${setup}" || setup_status=$?
  [[ "${shell_flags}" != *u* ]] || set -u
  return "${setup_status}"
}

_teleop_source_ros "${1:-required}"
