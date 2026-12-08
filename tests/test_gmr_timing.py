from types import SimpleNamespace

import pytest

from roboparty_teleop.processors.gmr import GMRBodyRetargeter


def test_gmr_timing_measures_solver_only_and_preserves_result(monkeypatch):
    now = [0]
    monkeypatch.setattr(
        "roboparty_teleop.processors.gmr.time.perf_counter_ns", lambda: now[0]
    )
    result = object()
    poses = {"Pelvis": object()}

    def solve(received):
        assert received is poses
        now[0] += 12_500_000
        return result

    def factory():
        now[0] += 1_000_000_000  # Lazy setup is not solver latency.
        return SimpleNamespace(retarget=solve)

    backend = GMRBodyRetargeter(factory=factory)
    assert backend.last_gmr_duration_ms is None
    assert backend.retarget(poses) is result
    assert backend.last_gmr_duration_ms == pytest.approx(12.5)


def test_gmr_timing_includes_failed_attempt_and_preserves_exception(monkeypatch):
    now = [0]
    monkeypatch.setattr(
        "roboparty_teleop.processors.gmr.time.perf_counter_ns", lambda: now[0]
    )
    failure = RuntimeError("solver failed")

    def solve(_poses):
        now[0] += 23_750_000
        raise failure

    backend = GMRBodyRetargeter(SimpleNamespace(retarget=solve))
    with pytest.raises(RuntimeError) as raised:
        backend.retarget({})
    assert raised.value is failure
    assert backend.last_gmr_duration_ms == pytest.approx(23.75)


def test_gmr_timing_missing_solver_has_no_fabricated_duration():
    backend = GMRBodyRetargeter()
    with pytest.raises(RuntimeError, match="not configured"):
        backend.retarget({})
    assert backend.last_gmr_duration_ms is None
