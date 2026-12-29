#!/usr/bin/env python3
"""Launch-time checks for the configured RP1 body retargeter."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from roboparty_teleop.config import (
    TeleopValidationError,
    expand_config_value,
    inspect_yaml_body_retarget,
)
from roboparty_teleop.runtime.hhtools_client import hhtools_worker_env


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _expand_optional(value: object) -> str | None:
    if value is None:
        return None
    try:
        expanded = expand_config_value(str(value))
    except TeleopValidationError as exc:
        raise SystemExit(_fail(str(exc))) from exc
    return str(expanded)


def _check_frax(info: dict) -> int:
    frax = dict(info.get("frax") or {})
    python = _expand_optional(frax.get("python") or os.environ.get("FRAX_PYTHON"))
    if not python:
        return _fail("frax retargeter requires frax.python or FRAX_PYTHON")
    if not Path(python).is_file():
        return _fail(
            f"FRAX python interpreter not found: {python}. Create it with ./scripts/setup_frax_env.sh"
        )
    for label, value in (
        ("frax.urdf", frax.get("urdf")),
        ("frax.spheres", frax.get("spheres")),
        ("ik_config", frax.get("ik_config") or info.get("ik_config")),
    ):
        path = _expand_optional(value)
        if not path:
            return _fail(f"frax retargeter requires {label}")
        if not Path(path).is_file():
            return _fail(f"{label} not found: {path}")
    result = subprocess.run(
        [python, "-E", "-c", "import elastiqp.jax, frax.ik"],
        check=False,
        capture_output=True,
        text=True,
        env=hhtools_worker_env(),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "import frax.ik failed").strip()
        return _fail(
            f"FRAX_PYTHON cannot import frax.ik ({python}): {detail[-500:]}. "
            "Run ./scripts/setup_frax_env.sh"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check GMR / SOMA / FRAX launch prerequisites")
    parser.add_argument("--config", required=True)
    parser.add_argument("--teleop-python", default=sys.executable)
    args = parser.parse_args(argv)

    info = inspect_yaml_body_retarget(args.config)
    kind = info.get("kind")
    if kind is None:
        return 0
    if kind == "gmr":
        probe = (
            "from roboparty_teleop.integrations import import_gmr_solver; "
            "import_gmr_solver()"
        )
        result = subprocess.run(
            [args.teleop_python, "-c", probe],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "import_gmr_solver failed").strip()
            return _fail(
                f"Official GMR solver is not importable in {args.teleop_python}: {detail[-500:]}. "
                "Install with: uv sync --extra gmr"
            )
        robot_xml = _expand_optional(info.get("robot_xml"))
        ik_config = _expand_optional(info.get("ik_config"))
        if not robot_xml or not ik_config:
            return _fail(
                "gmr retargeter requires robot_xml and ik_config; "
                "official GMR does not register RP1"
            )
        for label, path in (("robot_xml", robot_xml), ("ik_config", ik_config)):
            if not Path(path).is_file():
                return _fail(f"{label} not found: {path}")
        return 0
    if kind == "frax":
        return _check_frax(info)
    if kind == "none":
        return 0
    if kind != "soma":
        return _fail(f"unsupported retargeter {kind!r}")

    soma = dict(info.get("soma") or {})
    python = _expand_optional(soma.get("python") or os.environ.get("HHTOOLS_PYTHON"))
    calibration = _expand_optional(soma.get("calibration") or os.environ.get("RP1_SOMA_CALIBRATION"))
    robot = str(soma.get("robot") or "rp1")
    if not python:
        return _fail("soma retargeter requires soma.python or HHTOOLS_PYTHON")
    if not Path(python).is_file() and python not in {"python", "python3"}:
        return _fail(f"HHTools python interpreter not found: {python}")
    if not calibration:
        return _fail("soma retargeter requires soma.calibration or RP1_SOMA_CALIBRATION")
    if not Path(calibration).exists():
        return _fail(f"SOMA / HHTools calibration not found: {calibration}")
    check = (
        "from hhtools.robot.registry import get as get_preset; "
        f"get_preset({robot!r})"
    )
    result = subprocess.run(
        [python, "-E", "-c", check],
        check=False,
        capture_output=True,
        text=True,
        env=hhtools_worker_env(),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "import hhtools failed").strip()
        return _fail(
            f"HHTOOLS_PYTHON cannot import hhtools / rp1 preset ({python}): {detail[-500:]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
