"""Release failures reproduced with malformed on-disk data and API inputs."""
from pathlib import Path

import pytest

from rp_app.library.adapter import scan_local
from rp_app.library.validate import validate_smooth
from support.recordings import session_doc, write_session


@pytest.mark.parametrize(("field", "value"), [
    ("schema_version", []), ("schema_version", True), ("task", {}),
    ("status", []), ("start_time_ns", "broken"), ("closed_time_ns", float("inf")),
    ("topics", {}), ("topics", [17]), ("message_counts", []),
    ("message_counts", {"/imu": "broken"}), ("queue_dropped", -1),
    ("ego_enabled", "false"), ("ego", {"width": []}),
    ("missing_topics", [False]), ("processing", "corrupt"),
])
def test_bad_session_types_are_isolated(tmp_path: Path, field, value):
    write_session(tmp_path / "raw" / "healthy")
    write_session(tmp_path / "raw" / "bad", {**session_doc("bad"), field: value})
    snap = scan_local(tmp_path)
    assert not snap.recordings["healthy"].raw.unreadable
    assert snap.recordings["bad"].raw.unreadable
    assert field in snap.recordings["bad"].raw.parse_error


@pytest.mark.parametrize("processing", ["corrupt", [1], 42, True])
def test_bad_derived_metadata_does_not_abort_scan(tmp_path: Path, processing):
    write_session(tmp_path / "raw" / "healthy")
    write_session(tmp_path / "processed" / "broken", {"processing": processing})
    snap = scan_local(tmp_path)
    assert "healthy" in snap.recordings
    assert "broken" in snap.derived_by_id


@pytest.mark.parametrize("value", [True, False, "Infinity", "-Infinity", "NaN", "1e309", float("inf"), 10**400, 1e-323, [], {}])
def test_smoothing_rejects_nonfinite_and_boolean_values(value):
    assert set(validate_smooth(value, value)) == {"sigma", "gap"}


@pytest.mark.parametrize("value", [0.001, 60, "100", 1e100])
def test_smoothing_preserves_positive_finite_parameters(value):
    assert validate_smooth(value, value) == {}


@pytest.mark.parametrize("kind, doc", [
    ("replay", {"topics": {"/imu": "corrupt"}}),
    ("replay", {"warnings": {"bad": 1}}),
    ("replay", {"videos": {"/ego/left/video": {"frames": []}}}),
    ("processed", {"source": "/raw/healthy", "sigma_ms": []}),
    ("processed", {"source": "/raw/healthy", "joints": "bad"}),
    ("transfers", {"status": "complete", "source": {"files": []}}),
])
def test_corrupt_auxiliary_reports_leave_healthy_views_available(tmp_path, kind, doc):
    import json
    from rp_app.library import views
    from support.recordings import build, context
    write_session(tmp_path / "raw" / "healthy")
    path = tmp_path / kind / ("healthy.json" if kind == "transfers" else "healthy")
    if kind == "transfers":
        path.parent.mkdir(parents=True)
    else:
        path.mkdir(parents=True)
        path /= "report.json" if kind == "replay" else "smoothing_report.json"
    path.write_text(json.dumps(doc))
    x = build(tmp_path, "healthy")
    assert views.summarize(x, context()).session_id == "healthy"
    assert views.detail(x, context(), None).session_id == "healthy"


def test_bad_remote_row_isolated():
    from rp_app.library.metadata import isolate_remote_row
    from support.recordings import remote_row
    valid = remote_row("healthy")
    assert isolate_remote_row(valid) == valid
    bad = isolate_remote_row({**remote_row("bad"), "schema_version": []})
    assert bad["status"] == "unreadable"
    assert "schema_version" in bad["error"]
