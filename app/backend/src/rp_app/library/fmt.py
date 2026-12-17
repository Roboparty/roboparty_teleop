"""Display formatting shared by data views. Recordings are named and shown in Beijing time."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

BJ = timezone(timedelta(hours=8))
_ID_TIME = re.compile(r"^(\d{8})_(\d{6})_")


def ms_now() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def ms_to_iso(ms: int | None) -> str | None:
    return None if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="seconds")


def iso_to_ms(text: str | None) -> int | None:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def session_id_ms(session_id: str) -> int | None:
    """`20261214_143108_931f78f7` → epoch ms (the id is Beijing local time)."""
    match = _ID_TIME.match(session_id)
    if not match:
        return None
    try:
        dt = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S").replace(tzinfo=BJ)
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


def _bj(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=BJ)


def date_time(ms: int | None) -> str:
    return "—" if ms is None else _bj(ms).strftime("%Y-%m-%d %H:%M:%S")


def precise(ms: float | None) -> str:
    if ms is None:
        return "—"
    dt = _bj(int(ms))
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{int(ms) % 1000:03d}"


def short(ms: int | None) -> str:
    return "—" if ms is None else _bj(ms).strftime("%m-%d %H:%M")


def elapsed(seconds: float) -> str:
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes:02d}:{rest:04.1f}"


def nbytes(value: int | None) -> str:
    if value is None:
        return "—"
    gb, mb = 1024**3, 1024**2
    if value >= gb:
        return f"{value / gb:.1f} GB"
    if value >= mb:
        return f"{round(value / mb)} MB"
    if value >= 1024:
        return f"{round(value / 1024)} KB"
    return f"{value} B"


def short_id(session_id: str) -> str:
    parts = session_id.split("_")
    if len(parts) < 3 or len(session_id) <= 18:
        return session_id
    return f"{parts[0]}_...{parts[-1][-4:]}"
