"""Reuse of rp_teleop's verified recording tools (backend/docs/data.md §3.3).

`transfer.py` is stdlib-only, so it is loaded straight from the rp_teleop tree: path checks,
deletion plans, fingerprinted deletes and `.transfer.lock` stay exactly the original code.
`replay.py` needs the replay virtualenv, so only its pure cache rules are mirrored here, with the
cache version read from the source so the two cannot drift silently.
"""

from __future__ import annotations

from functools import lru_cache
import importlib.util
from pathlib import Path
import re
from types import ModuleType
from typing import Any


TRANSFER_REL = Path("src/rp_teleop/recording/transfer.py")
REPLAY_REL = Path("src/rp_teleop/recording/replay.py")
REPLAY_SCRIPT_REL = Path("scripts/replay_recording.sh")
SMOOTH_SCRIPT_REL = Path("scripts/smooth_recording.py")
REPLAY_VENV_REL = Path(".venv-replay")

DEFAULT_REPLAY_OPTIONS = {"preview_width": 960, "stale_ms": 100, "hand_stale_ms": 250}
_FALLBACK_CACHE_VERSION = 4


@lru_cache(maxsize=4)
def load_transfer(teleop_dir: Path) -> ModuleType:
    path = Path(teleop_dir) / TRANSFER_REL
    spec = importlib.util.spec_from_file_location("rp_teleop_recording_transfer", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load rp_teleop transfer module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=4)
def replay_cache_version(teleop_dir: Path) -> int:
    try:
        text = (Path(teleop_dir) / REPLAY_REL).read_text(encoding="utf-8")
    except OSError:
        return _FALLBACK_CACHE_VERSION
    match = re.search(r"^CACHE_VERSION\s*=\s*(\d+)", text, re.M)
    return int(match.group(1)) if match else _FALLBACK_CACHE_VERSION


def replay_options(teleop_dir: Path) -> dict[str, Any]:
    """The signature inputs replay_recording.sh uses with its defaults (we never override them)."""
    return {"cache_version": replay_cache_version(teleop_dir), **DEFAULT_REPLAY_OPTIONS}


def cache_signatures_match(previous: Any, expected: Any) -> bool:
    """Same rule as `replay.cache_signatures_match`: legacy `source` paths are metadata, not inputs."""
    if not isinstance(previous, dict) or not isinstance(expected, dict):
        return False
    previous = dict(previous)
    expected = dict(expected)
    previous.pop("source", None)
    expected.pop("source", None)
    return previous == expected


def replay_env_ready(teleop_dir: Path) -> bool:
    venv = Path(teleop_dir) / REPLAY_VENV_REL
    return (venv / "bin" / "python").exists()
