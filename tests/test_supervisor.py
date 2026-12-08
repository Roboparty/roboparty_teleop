from __future__ import annotations

import threading

import numpy as np
import pytest

from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runtime import ReferenceState, ReferenceSupervisor


class FakeClock:
    def __init__(self) -> None:
        self.now_ns = 0

    def __call__(self) -> int:
        return self.now_ns

    def advance_ms(self, value: float) -> None:
        self.now_ns += int(value * 1_000_000)


def reference(sequence: int, *, source_timestamp_ns: int | None = None):
    return RobotReference(
        sequence_id=sequence,
        source_timestamp_ns=(
            sequence if source_timestamp_ns is None else source_timestamp_ns
        ),
        processor="rp1_gmr",
        joint_position=[float(sequence)],
    )


def supervisor(clock: FakeClock, *, stale_action="hold_last"):
    return ReferenceSupervisor(
        delayed_after_ms=100,
        stale_after_ms=200,
        stale_action=stale_action,
        rate_window_s=1.0,
        clock_ns=clock,
    )


def test_starting_live_delayed_and_health_fields():
    clock = FakeClock()
    monitor = supervisor(clock)

    assert monitor.health_snapshot().state is ReferenceState.STARTING
    assert monitor.health_snapshot().age_ms is None
    assert monitor.health_snapshot().sequence is None
    assert monitor.tick() is None

    first = reference(1)
    assert monitor.observe(first)
    assert monitor.latest_reference().sequence_id == first.sequence_id
    health = monitor.health_snapshot()
    assert health.state is ReferenceState.LIVE
    assert health.age_ms == 0
    assert health.rate_hz == 0
    assert health.sequence == 1
    assert monitor.tick().sequence_id == first.sequence_id

    clock.advance_ms(100)
    health = monitor.health_snapshot()
    assert health.state is ReferenceState.DELAYED
    assert health.age_ms == 100
    assert monitor.tick().sequence_id == first.sequence_id


def test_stale_holds_last_output_until_fresh_reference_and_post_loss_a_edge():
    clock = FakeClock()
    monitor = supervisor(clock)
    first = reference(1)
    second = reference(2)

    monitor.observe(first)
    assert monitor.tick().sequence_id == first.sequence_id
    clock.advance_ms(200)
    assert monitor.health_snapshot().state is ReferenceState.STALE
    assert monitor.tick().sequence_id == first.sequence_id

    # A was already held when tracking was lost, so it cannot re-arm output.
    assert not monitor.observe_buttons(right_primary=True)
    monitor.observe(second)
    assert monitor.health_snapshot().state is ReferenceState.WAIT_REARM
    assert monitor.tick().sequence_id == first.sequence_id

    assert not monitor.observe_buttons(right_primary=False)
    assert monitor.health_snapshot().state is ReferenceState.WAIT_REARM
    assert monitor.observe_buttons(right_primary=True)
    assert monitor.health_snapshot().state is ReferenceState.LIVE
    assert monitor.tick().sequence_id == second.sequence_id


def test_a_request_can_be_latched_while_stale_but_needs_fresh_reference():
    clock = FakeClock()
    monitor = supervisor(clock)
    first = reference(1)
    second = reference(2)

    monitor.observe(first)
    monitor.tick()
    clock.advance_ms(250)
    assert monitor.state is ReferenceState.STALE
    assert not monitor.observe_buttons(right_primary=False)
    assert not monitor.observe_buttons(right_primary=True)
    assert monitor.state is ReferenceState.STALE

    monitor.observe(second)
    assert monitor.state is ReferenceState.LIVE
    assert monitor.tick().sequence_id == second.sequence_id


def test_stop_policy_suppresses_output_while_stale_and_waiting_for_rearm():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    monitor.observe(reference(1))
    assert monitor.tick() is not None

    clock.advance_ms(250)
    assert monitor.tick() is None
    monitor.observe(reference(2))
    assert monitor.state is ReferenceState.WAIT_REARM
    assert monitor.tick() is None


def test_duplicate_reference_does_not_refresh_freshness_or_rate():
    clock = FakeClock()
    monitor = supervisor(clock)
    first = reference(1)

    assert monitor.observe(first)
    clock.advance_ms(150)
    assert not monitor.observe(first)
    health = monitor.health_snapshot()
    assert health.state is ReferenceState.DELAYED
    assert health.age_ms == 150
    assert health.rate_hz == 0

    clock.advance_ms(50)
    assert monitor.state is ReferenceState.STALE


def test_gap_is_detected_before_a_resumed_producer_updates_receive_time():
    clock = FakeClock()
    monitor = supervisor(clock)
    first = reference(1)
    second = reference(2)
    monitor.observe(first)
    monitor.tick()

    # There was no intervening tick, but the 250 ms producer gap still counts.
    clock.advance_ms(250)
    monitor.observe(second)
    assert monitor.state is ReferenceState.WAIT_REARM
    assert monitor.tick().sequence_id == first.sequence_id


def test_rate_uses_only_genuinely_new_references_in_rolling_window():
    clock = FakeClock()
    monitor = supervisor(clock)
    monitor.observe(reference(1))
    clock.advance_ms(20)
    monitor.observe(reference(2))
    clock.advance_ms(20)
    monitor.observe(reference(3))
    assert monitor.health_snapshot().rate_hz == pytest.approx(50.0)

    clock.advance_ms(981)
    # All three old samples have fallen outside the one-second rate window.
    assert monitor.health_snapshot().rate_hz == 0.0


def test_right_b_cancels_a_request_and_requires_a_new_release_and_press():
    clock = FakeClock()
    monitor = supervisor(clock)
    monitor.observe(reference(1))
    monitor.tick()
    clock.advance_ms(250)
    assert monitor.state is ReferenceState.STALE

    monitor.observe_buttons(right_primary=False)
    monitor.observe_buttons(right_primary=True)
    monitor.observe_buttons(right_primary=False, right_secondary=True)
    monitor.observe(reference(2))
    assert monitor.state is ReferenceState.WAIT_REARM

    assert not monitor.observe_buttons(right_primary=True)
    assert not monitor.observe_buttons(right_primary=False)
    assert monitor.observe_buttons(right_primary=True)


def test_observe_health_and_tick_are_safe_from_separate_threads():
    monitor = ReferenceSupervisor(
        delayed_after_ms=1_000,
        stale_after_ms=2_000,
    )
    errors = []
    start = threading.Barrier(3)

    def produce():
        try:
            start.wait()
            for sequence in range(1, 501):
                monitor.observe(reference(sequence))
        except BaseException as error:  # pragma: no cover - failure capture
            errors.append(error)

    def consume():
        try:
            start.wait()
            for _ in range(500):
                monitor.tick()
                monitor.health_snapshot()
        except BaseException as error:  # pragma: no cover - failure capture
            errors.append(error)

    producer = threading.Thread(target=produce)
    consumer = threading.Thread(target=consume)
    producer.start()
    consumer.start()
    start.wait()
    producer.join(timeout=1)
    consumer.join(timeout=1)

    assert not producer.is_alive()
    assert not consumer.is_alive()
    assert not errors
    assert monitor.health_snapshot().sequence == 500


def test_observe_copies_mutable_reference_payload_for_cross_thread_ownership():
    clock = FakeClock()
    monitor = supervisor(clock)
    values = np.asarray([1.0, 2.0])
    item = RobotReference(
        sequence_id=1,
        source_timestamp_ns=1,
        processor="rp1_gmr",
        joint_position=values[:],
    )
    monitor.observe(item)
    values[:] = 99.0
    assert tuple(monitor.tick().joint_position) == (1.0, 2.0)


def test_late_solver_result_is_rejected_using_input_monotonic_time():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    clock.advance_ms(250)
    assert not monitor.observe(
        reference(1), input_observed_monotonic_ns=0
    )
    assert monitor.state is ReferenceState.STALE
    assert monitor.tick() is None

    monitor.observe_buttons(right_primary=False)
    monitor.observe_buttons(right_primary=True)
    assert monitor.observe(
        reference(2), input_observed_monotonic_ns=clock.now_ns
    )
    assert monitor.state is ReferenceState.LIVE


def test_mark_stale_requires_rearm_even_before_reference_age_threshold():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    monitor.observe(reference(1))
    monitor.mark_stale()
    assert monitor.state is ReferenceState.WAIT_REARM
    assert monitor.tick() is None


def test_left_x_rising_edge_manually_stops_output_until_right_a_rearms():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="hold_last")
    monitor.observe(reference(1))
    assert monitor.tick() is not None

    assert monitor.observe_buttons(
        left_primary=False, right_primary=False
    )
    assert not monitor.observe_buttons(
        left_primary=True, right_primary=False
    )
    assert monitor.state is ReferenceState.MANUAL_STOP
    # Manual stop always suppresses publication, even with hold_last selected.
    assert monitor.tick() is None

    monitor.observe(reference(2))
    assert not monitor.observe_buttons(
        left_primary=True, right_primary=True
    )
    assert monitor.state is ReferenceState.MANUAL_STOP
    assert not monitor.observe_buttons(
        left_primary=False, right_primary=False
    )
    assert monitor.observe_buttons(
        left_primary=False, right_primary=True
    )
    assert monitor.state is ReferenceState.LIVE
    assert monitor.tick().sequence_id == 2


def test_left_x_has_priority_over_right_a_when_pressed_together():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    monitor.observe(reference(1))
    monitor.observe_buttons(left_primary=False, right_primary=False)
    assert not monitor.observe_buttons(left_primary=True, right_primary=True)
    assert monitor.state is ReferenceState.MANUAL_STOP
    assert monitor.tick() is None


def test_missing_controller_does_not_count_as_right_a_release():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    monitor.observe(reference(1))
    # A was held before the manual stop.
    monitor.observe_buttons(left_primary=False, right_primary=True)
    monitor.observe_buttons(left_primary=True, right_primary=True)
    monitor.observe(reference(2))

    monitor.observe_buttons(left_primary=False, right_primary=None)
    assert not monitor.observe_buttons(left_primary=False, right_primary=True)
    assert monitor.state is ReferenceState.MANUAL_STOP
    monitor.observe_buttons(left_primary=False, right_primary=False)
    assert monitor.observe_buttons(left_primary=False, right_primary=True)


def test_manual_stop_reason_remains_visible_if_raw_reference_becomes_stale():
    clock = FakeClock()
    monitor = supervisor(clock, stale_action="stop")
    monitor.observe(reference(1))
    monitor.observe_buttons(left_primary=False, right_primary=False)
    monitor.observe_buttons(left_primary=True, right_primary=False)
    clock.advance_ms(250)
    assert monitor.state is ReferenceState.MANUAL_STOP


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"delayed_after_ms": 0}, "delayed_after_ms"),
        ({"delayed_after_ms": 200, "stale_after_ms": 200}, "stale_after_ms"),
        ({"rate_window_s": 0}, "rate_window_s"),
        ({"stale_action": "return_default"}, "return_default"),
    ],
)
def test_configuration_is_validated(kwargs, message):
    with pytest.raises((ValueError, TypeError), match=message):
        ReferenceSupervisor(**kwargs)
