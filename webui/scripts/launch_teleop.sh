#!/usr/bin/env bash
# Started by the web console, not by hand.
# Does what rp_teleop/scripts/run_*.sh do (those files are left untouched):
# load ROS via the project's ros_environment.sh, then run teleop in rp_teleop's uv env.
# Usage: launch_teleop.sh <rp_teleop dir> <extras, comma separated> <config> [teleop flags...]
set -euo pipefail

project_dir="$1"
extras="$2"
config="$3"
shift 3

cd -- "$project_dir"
source "$project_dir/scripts/ros_environment.sh"
rp_source_ros "$project_dir"

extra_args=()
IFS=',' read -r -a extra_list <<< "$extras"
for extra in "${extra_list[@]}"; do
  if [[ -n "$extra" ]]; then
    extra_args+=(--extra "$extra")
  fi
done

# Keep separately installed device SDKs (PN / XRobot), same as run_*.sh.
exec uv run --locked --inexact "${extra_args[@]}" python -m rp_teleop --config "$config" "$@"
