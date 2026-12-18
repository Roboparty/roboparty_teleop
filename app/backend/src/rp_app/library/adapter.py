"""Local recording adapter (backend/docs/data.md §3.2).

One synchronous scan of `<local_recordings_dir>/{raw,.incoming,transfers,replay,processed}` produces an
immutable snapshot of file facts. A broken file marks only its own entry; it never fails the scan.
The domain layer never builds paths or parses these files itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from typing import Any

from .tools import cache_signatures_match
from .metadata import metadata_error

SESSION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")


def valid_session_name(name: str) -> bool:
    """Same rule as `transfer.session_name`: no hidden names, separators or `..`."""
    return bool(SESSION_NAME.fullmatch(name)) and ".." not in name


@dataclass(frozen=True)
class RawCopy:
    path: Path
    session: dict[str, Any] | None
    parse_error: str | None
    bytes: int

    @property
    def unreadable(self) -> bool:
        return self.session is None


@dataclass(frozen=True)
class ReplayCache:
    path: Path
    report: dict[str, Any] | None
    parse_error: str | None
    rrd_bytes: int | None

    @property
    def total_bytes(self) -> int:
        return self.rrd_bytes or 0

    def candidate(self, options: dict[str, Any]) -> bool:
        """Cheap list-time check: complete report, `.rrd` size and replay options match. Not a validation."""
        r = self.report
        if not r or r.get("status") != "complete" or self.rrd_bytes is None or r.get("rrd_bytes") != self.rrd_bytes:
            return False
        sig = r.get("signature")
        if not isinstance(sig, dict):
            return False
        return all(sig.get(k) == v for k, v in options.items())


@dataclass(frozen=True)
class DerivedCopy:
    derived_id: str
    path: Path
    source_session_id: str | None
    report: dict[str, Any] | None
    bytes: int


@dataclass
class LocalRecording:
    session_id: str
    raw: RawCopy | None = None
    incoming_bytes: int | None = None
    transfer: dict[str, Any] | None = None
    transfer_error: str | None = None
    replay: ReplayCache | None = None
    derived: list[DerivedCopy] = field(default_factory=list)


@dataclass(frozen=True)
class LocalSnapshot:
    root: Path
    recordings: dict[str, LocalRecording]
    derived_by_id: dict[str, DerivedCopy]


def dir_bytes(path: Path) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            full = os.path.join(dirpath, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if not os.path.islink(full):
                total += st.st_size
    return total


def _read_json(path: Path, *, transfer: bool = False) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"{path.name} 不存在"
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{path.name}: {exc}"
    except json.JSONDecodeError as exc:
        return None, f"{path.name}: {exc}"
    if not isinstance(data, dict):
        return None, f"{path.name} 不是 JSON 对象"
    error = metadata_error(path.name, data, transfer=transfer)
    return (None, error) if error else (data, None)


def _children(directory: Path) -> list[Path]:
    if directory.is_symlink() or not directory.is_dir():
        return []
    try:
        return sorted(directory.iterdir())
    except OSError:
        return []


def scan_local(root: Path, *, active_transfers: frozenset[str] = frozenset()) -> LocalSnapshot:
    """Scan the local recordings root once. `active_transfers` keeps live `transferring` records as-is."""
    root = Path(root)
    recs: dict[str, LocalRecording] = {}

    def entry(name: str) -> LocalRecording:
        rec = recs.get(name)
        if rec is None:
            rec = recs[name] = LocalRecording(session_id=name)
        return rec

    for path in _children(root / "raw"):
        if not valid_session_name(path.name) or path.is_symlink() or not path.is_dir():
            continue
        session, error = _read_json(path / "session.json")
        entry(path.name).raw = RawCopy(path=path, session=session, parse_error=error, bytes=dir_bytes(path))

    for path in _children(root / ".incoming"):
        if valid_session_name(path.name) and path.is_dir() and not path.is_symlink():
            entry(path.name).incoming_bytes = dir_bytes(path)

    for path in _children(root / "transfers"):
        if path.suffix != ".json" or path.is_symlink() or not valid_session_name(path.stem):
            continue
        record, error = _read_json(path, transfer=True)
        rec = entry(path.stem)
        if record is not None and record.get("status") == "transferring" and path.stem not in active_transfers:
            # Left behind by a killed process or power loss (data.md §3.2): treat as interrupted.
            record = {**record, "status": "interrupted"}
        rec.transfer, rec.transfer_error = record, error

    for path in _children(root / "replay"):
        if not valid_session_name(path.name) or path.is_symlink() or not path.is_dir():
            continue
        report, error = _read_json(path / "report.json")
        rrd = path / "replay.rrd"
        try:
            rrd_bytes = rrd.stat().st_size if rrd.is_file() and not rrd.is_symlink() else None
        except OSError:
            rrd_bytes = None
        entry(path.name).replay = ReplayCache(path=path, report=report, parse_error=error, rrd_bytes=rrd_bytes)

    derived: dict[str, DerivedCopy] = {}
    for path in _children(root / "processed"):
        if not valid_session_name(path.name) or path.is_symlink() or not path.is_dir():
            continue
        report, _ = _read_json(path / "smoothing_report.json")
        session, _ = _read_json(path / "session.json")
        source = None
        processing = (session or {}).get("processing") if session else None
        src_path = (processing or {}).get("source") or (report or {}).get("source")
        if isinstance(src_path, str) and src_path:
            source = Path(src_path).name
        derived[path.name] = DerivedCopy(
            derived_id=path.name, path=path, source_session_id=source, report=report, bytes=dir_bytes(path),
        )

    return LocalSnapshot(root=root, recordings=recs, derived_by_id=derived)


# -- full replay cache validation ------------------------------------------------------


def sha256_file(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _identity(path: Path) -> tuple[Any, ...]:
    st = path.stat()
    return (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)


def replay_sources(session_dir: Path) -> list[Path]:
    bags = sorted((session_dir / "bag").glob("*.mcap"))
    manifest = session_dir / "bag" / "metadata.yaml"
    return [session_dir / "session.json", *bags, *([manifest] if manifest.is_file() else [])]


def expected_signature(session_dir: Path, options: dict[str, Any]) -> dict[str, Any]:
    """The signature `replay.build_replay` writes for this source and these options."""
    return {
        "cache_version": options["cache_version"],
        "hashes": {str(p.relative_to(session_dir)): sha256_file(p) for p in replay_sources(session_dir)},
        "preview_width": options["preview_width"],
        "stale_ms": options["stale_ms"],
        "hand_stale_ms": options["hand_stale_ms"],
    }


@dataclass(frozen=True)
class ReplayCheck:
    valid: bool
    reason: str
    rrd_sha256: str | None = None
    report: dict[str, Any] | None = None


class ReplayVerifier:
    """Full source-signature and `.rrd` check, memoised on every input's file identity."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[tuple[Any, ...], ReplayCheck]] = {}

    def invalidate(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._cache.clear()
            else:
                self._cache.pop(session_id, None)

    @staticmethod
    def _key(root: Path, session_id: str, options: dict[str, Any]) -> tuple[Any, ...] | ReplayCheck:
        raw_dir, out_dir = root / "raw" / session_id, root / "replay" / session_id
        report_path, rrd_path = out_dir / "report.json", out_dir / "replay.rrd"
        if not raw_dir.is_dir():
            return ReplayCheck(False, "本机无原始数据, 无法核对源签名")
        if not report_path.is_file() or not rrd_path.is_file():
            return ReplayCheck(False, "回放缓存未生成")
        try:
            return (
                tuple(sorted(options.items())),
                tuple(_identity(p) for p in replay_sources(raw_dir)),
                _identity(report_path),
                _identity(rrd_path),
            )
        except OSError as exc:
            return ReplayCheck(False, f"读取回放缓存失败: {exc}")

    def cached(self, root: Path, session_id: str, options: dict[str, Any]) -> ReplayCheck | None:
        """A previous full result that still matches every input identity, without hashing anything."""
        key = self._key(root, session_id, options)
        if isinstance(key, ReplayCheck):
            return key
        with self._lock:
            hit = self._cache.get(session_id)
        return hit[1] if hit is not None and hit[0] == key else None

    def verify(self, root: Path, session_id: str, options: dict[str, Any]) -> ReplayCheck:
        raw_dir, out_dir = root / "raw" / session_id, root / "replay" / session_id
        report_path, rrd_path = out_dir / "report.json", out_dir / "replay.rrd"
        key = self._key(root, session_id, options)
        if isinstance(key, ReplayCheck):
            return key
        with self._lock:
            hit = self._cache.get(session_id)
        if hit is not None and hit[0] == key:
            return hit[1]
        result = self._verify_uncached(raw_dir, report_path, rrd_path, options)
        with self._lock:
            self._cache[session_id] = (key, result)
        return result

    @staticmethod
    def _verify_uncached(raw_dir: Path, report_path: Path, rrd_path: Path, options: dict[str, Any]) -> ReplayCheck:
        report, error = _read_json(report_path)
        if report is None:
            return ReplayCheck(False, error or "report.json 无法读取")
        if report.get("status") != "complete":
            return ReplayCheck(False, f"回放缓存状态为 {report.get('status')}", report=report)
        try:
            expected = expected_signature(raw_dir, options)
        except OSError as exc:
            return ReplayCheck(False, f"读取源文件失败: {exc}", report=report)
        if not cache_signatures_match(report.get("signature"), expected):
            return ReplayCheck(False, "源文件, 回放参数或缓存版本已变化, 缓存已失效", report=report)
        try:
            size = rrd_path.stat().st_size
            digest = sha256_file(rrd_path)
        except OSError as exc:
            return ReplayCheck(False, f"读取 replay.rrd 失败: {exc}", report=report)
        if report.get("rrd_bytes") != size or report.get("rrd_sha256") != digest:
            return ReplayCheck(False, "replay.rrd 与报告记录的字节数或 SHA256 不一致", report=report)
        return ReplayCheck(True, "", rrd_sha256=digest, report=report)
