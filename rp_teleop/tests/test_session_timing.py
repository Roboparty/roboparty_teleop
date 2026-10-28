from types import SimpleNamespace

from rp_teleop.runtime import session


def test_session_work_exactly_one_period_does_not_skip_next_tick(monkeypatch):
    clock, ticks, waits, closed = [0], [], [], []
    monkeypatch.setattr(session.time, 'monotonic_ns', lambda: clock[0])

    def wait(seconds):
        waits.append(seconds)
        if len(ticks) == 3:
            return True
        clock[0] += round(seconds * 1e9)
        return False

    def tick():
        ticks.append(clock[0])
        clock[0] += 20_000_000
        return None

    fake = SimpleNamespace(
        start=lambda: None, close=lambda: closed.append(True),
        config=SimpleNamespace(host='localhost'), server=SimpleNamespace(get_port=lambda: 8082),
        _stop=SimpleNamespace(wait=wait),
        observer=SimpleNamespace(raise_if_failed=lambda: None, submit=lambda _: None),
        live=SimpleNamespace(config=SimpleNamespace(tick_hz=50), tick=tick,
                             stop=SimpleNamespace(is_set=lambda: False)),
    )
    session.TeleopSession.run(fake)
    assert ticks == [20_000_000, 40_000_000, 60_000_000]
    assert all(delay >= 0 for delay in waits)
    assert closed == [True]


def test_stop_during_wait_prevents_tick_and_closes(monkeypatch):
    closed = []
    fake = SimpleNamespace(
        start=lambda: None, close=lambda: closed.append(True),
        config=SimpleNamespace(host='localhost'), server=SimpleNamespace(get_port=lambda: 8082),
        _stop=SimpleNamespace(wait=lambda _: True),
        observer=None,
        live=SimpleNamespace(config=SimpleNamespace(tick_hz=50)),
    )
    session.TeleopSession.run(fake)
    assert closed == [True]
