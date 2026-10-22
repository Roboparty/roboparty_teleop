import json

from rp_teleop.runtime.performance import PerformanceLog


def test_summary_file_counts_gap_latency_and_idle_without_console(tmp_path, capsys):
    clock = [0]
    perf = PerformanceLog("body", True, directory=tmp_path, clock=lambda: clock[0])
    perf.sample("result", now=100_000_000, duration_ns=20_000_000)
    perf.sample("result", now=300_000_000, duration_ns=40_000_000)
    clock[0] = 1_000_000_000
    perf.report()
    clock[0] = 2_000_000_000
    perf.report()
    rows = [json.loads(line[line.index('{'):]) for line in (tmp_path / 'body.log').read_text().splitlines()]
    active, idle = [row['streams']['result'] for row in rows]
    assert active == dict(hz=2.0, max_gap_ms=200.0, age_ms=700.0, mean_ms=30.0, max_ms=40.0)
    assert idle['hz'] == 0 and idle['age_ms'] == 1700
    assert idle['mean_ms'] is None
    assert capsys.readouterr() == ('', '')


def test_disabled_does_not_create_directory(tmp_path):
    directory = tmp_path / 'disabled'
    perf = PerformanceLog('source', False, directory=directory)
    perf.sample('body')
    perf.report()
    assert not directory.exists()
