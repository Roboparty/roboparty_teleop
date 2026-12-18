# shellcheck shell=bash
source "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/capture_interfaces.sh"

# Load workstation interfaces only when the selected config enables recording.
resolve_capture_environment() {
  local capture_python="$1" capture_config="$2" capture_project_root="$3" capture_enabled
  capture_enabled="$("$capture_python" - "$capture_config" <<'PYTHON'
import sys
from unified_teleop.config import load_config
print("true" if load_config(sys.argv[1]).recording["enabled"] else "false")
PYTHON
  )" || return 1
  [[ "$capture_enabled" == true ]] || return 0
  load_capture_interfaces "$capture_python" "$capture_project_root"
}
