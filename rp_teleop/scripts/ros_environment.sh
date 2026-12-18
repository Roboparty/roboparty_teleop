#!/usr/bin/env bash
# Source from launchers. Interface checks never start a ROS node.
rp_source_ros() {
  local rp_project="$1" rp_capture_mode="${2:-required}" rp_result=0 rp_nounset=false rp_root
  [[ $- == *u* ]] && rp_nounset=true
  set +u
  if [[ -f "/opt/ros/humble/setup.bash" ]]; then
    source "/opt/ros/humble/setup.bash" || rp_result=$?
  fi
  if [[ "$rp_nounset" == true ]]; then set -u; fi
  [[ "$rp_result" == 0 ]] || return "$rp_result"
  export PYTHONNOUSERSITE=1
  case "$rp_capture_mode" in
    disabled) return 0 ;;
    required) ;;
    *) printf 'Unknown capture environment mode: %s\n' "$rp_capture_mode" >&2; return 1 ;;
  esac
  rp_root="$(cd -- "$rp_project/.." && pwd)" || return 1
  source "$rp_root/scripts/lib/capture_interfaces.sh" || return 1
  load_capture_interfaces /usr/bin/python3 "$rp_root"
}

# Match argparse's last --[no-]recording flag. Teleop defaults to no recording.
rp_source_teleop_ros() {
  local rp_project="$1" rp_capture_mode=disabled rp_arg
  shift
  for rp_arg in "$@"; do
    case "$rp_arg" in
      --recording) rp_capture_mode=required ;;
      --no-recording) rp_capture_mode=disabled ;;
    esac
  done
  rp_source_ros "$rp_project" "$rp_capture_mode"
}
