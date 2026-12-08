#!/usr/bin/env bash
# Create the separate FRAX interpreter used by the frax retargeter.
#
# frax.ik needs jax >= 0.9.1, which needs Python >= 3.11, while the teleop
# venv stays on the ROS 2 system Python. The teleop process starts this
# interpreter as a JSON-line worker (roboparty_teleop/runtime/frax_worker.py).
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
frax_venv="${FRAX_VENV:-${project_root}/.venv-frax}"
frax_python_version="${FRAX_PYTHON_VERSION:-3.12}"
frax_spec="${FRAX_SPEC:-frax[ik]==0.2.0}"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required: https://docs.astral.sh/uv/" >&2
  exit 1
fi

if [[ ! -x "${frax_venv}/bin/python" ]]; then
  uv venv --python "${frax_python_version}" "${frax_venv}"
fi
# CPU jaxlib is enough: live retargeting solves one small QP per tick.
uv pip install --python "${frax_venv}/bin/python" "${frax_spec}"

JAX_PLATFORMS=cpu "${frax_venv}/bin/python" -E -c \
  "import elastiqp.jax, frax.ik, jax; print('frax.ik ready with jax', jax.__version__)"
echo "FRAX_PYTHON=${frax_venv}/bin/python"
