# shellcheck shell=bash
# Requires project_root. Sets teleop_python or exits.
# If the repo venv cannot import xrobotoolkit_sdk, attach TELEOP_PYTHON_SITE.
teleop_python="${ROBOPARTY_TELEOP_PYTHON:-${UNIFIED_TELEOP_PYTHON:-${project_root}/.venv/bin/python}}"
if [[ ! -x "${teleop_python}" ]]; then
  echo "Python environment not found: ${teleop_python}" >&2
  echo "Set ROBOPARTY_TELEOP_PYTHON or create the repo venv:" >&2
  echo "  uv venv --python /usr/bin/python3 --system-site-packages" >&2
  echo "  uv sync --locked --python /usr/bin/python3 --extra test --extra zmq --extra viewer --extra gmr" >&2
  exit 1
fi

if ! "${teleop_python}" -c "import xrobotoolkit_sdk" >/dev/null 2>&1; then
  if [[ -z "${TELEOP_PYTHON_SITE:-}" ]]; then
    _sdk_python_info="$("${teleop_python}" -c 'import sys, sysconfig; print(f"{sys.version_info.major}.{sys.version_info.minor}", sysconfig.get_config_var("EXT_SUFFIX"))')"
    read -r _sdk_python_version _sdk_extension <<< "${_sdk_python_info}"
    _sdk_candidates=()
    if [[ -n "${CONDA_PREFIX:-}" ]]; then
      _sdk_candidates+=("${CONDA_PREFIX}/lib/python${_sdk_python_version}/site-packages")
    fi
    _sdk_candidates+=("${HOME}/miniconda3/envs/gmr/lib/python${_sdk_python_version}/site-packages")
    for _sdk_site in "${_sdk_candidates[@]}"; do
      if [[ -f "${_sdk_site}/xrobotoolkit_sdk${_sdk_extension}" ||
            -f "${_sdk_site}/xrobotoolkit_sdk.abi3.so" ||
            -f "${_sdk_site}/xrobotoolkit_sdk.so" ||
            -d "${_sdk_site}/xrobotoolkit_sdk" ]]; then
        TELEOP_PYTHON_SITE="${_sdk_site}"
        break
      fi
    done
    unset _sdk_site _sdk_candidates _sdk_python_info _sdk_python_version _sdk_extension
  fi
  if [[ -n "${TELEOP_PYTHON_SITE:-}" ]]; then
    export TELEOP_PYTHON_SITE
    case ":${PYTHONPATH:-}:" in
      *":${TELEOP_PYTHON_SITE}:"*) ;;
      *) export PYTHONPATH="${TELEOP_PYTHON_SITE}${PYTHONPATH:+:${PYTHONPATH}}" ;;
    esac
  fi
fi
