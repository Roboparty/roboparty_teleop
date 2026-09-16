# shellcheck shell=bash
# Requires project_root. Sets teleop_python or exits.
# If the repo venv cannot import xrobotoolkit_sdk, attach TELEOP_PYTHON_SITE.
teleop_python="${UNIFIED_TELEOP_PYTHON:-${project_root}/.venv/bin/python}"
if [[ ! -x "${teleop_python}" ]]; then
  echo "Python environment not found: ${teleop_python}" >&2
  echo "Set UNIFIED_TELEOP_PYTHON or create the repo venv:" >&2
  echo "  uv venv --python 3.10 --system-site-packages" >&2
  echo "  uv sync --extra test --extra zmq --extra viewer --extra gmr" >&2
  exit 1
fi

_teleop_sdk_site() {
  local site="$1"
  [[ -n "${site}" ]] || return 1
  [[ -e "${site}/xrobotoolkit_sdk.cpython-310-x86_64-linux-gnu.so" ]] && return 0
  [[ -d "${site}/xrobotoolkit_sdk" ]] && return 0
  compgen -G "${site}/xrobotoolkit_sdk*.so" >/dev/null
}

if ! "${teleop_python}" -c "import xrobotoolkit_sdk" >/dev/null 2>&1; then
  if [[ -z "${TELEOP_PYTHON_SITE:-}" ]]; then
    _sdk_candidates=()
    if [[ -n "${CONDA_PREFIX:-}" ]]; then
      _sdk_candidates+=("${CONDA_PREFIX}/lib/python3.10/site-packages")
    fi
    _sdk_candidates+=("${HOME}/miniconda3/envs/gmr/lib/python3.10/site-packages")
    for _sdk_site in "${_sdk_candidates[@]}"; do
      if _teleop_sdk_site "${_sdk_site}"; then
        TELEOP_PYTHON_SITE="${_sdk_site}"
        break
      fi
    done
    unset _sdk_site _sdk_candidates
  fi
  if [[ -n "${TELEOP_PYTHON_SITE:-}" ]]; then
    export TELEOP_PYTHON_SITE
    case ":${PYTHONPATH:-}:" in
      *":${TELEOP_PYTHON_SITE}:"*) ;;
      *) export PYTHONPATH="${TELEOP_PYTHON_SITE}${PYTHONPATH:+:${PYTHONPATH}}" ;;
    esac
  fi
fi
unset -f _teleop_sdk_site
