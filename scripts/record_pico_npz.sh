#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="${project_root}${TELEOP_PYTHON_SITE:+:${TELEOP_PYTHON_SITE}}${PYTHONPATH:+:${PYTHONPATH}}"

# Same XRobot / Pico interpreter as the live teleop scripts. HHTools is not imported.
# shellcheck disable=SC1091
source "${project_root}/scripts/lib/resolve_teleop_python.sh"

if ! "${teleop_python}" -c "import numpy" >/dev/null 2>&1; then
  echo "Missing Python module 'numpy' in ${teleop_python}" >&2
  exit 1
fi

echo "Recording PICO body → HHTools NPZ with ${teleop_python}"
echo "Default: 5s delay to get into pose, then record. Override with --delay. Ctrl-C finishes the file."
exec "${teleop_python}" -m roboparty_teleop.tools.record_pico "$@"
