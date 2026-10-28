"""Worker entry points; native dependencies are created in their owner process."""

import time

from ..contracts.frames import TargetCandidate
from ..contracts.targets import HandTarget
from ..processors.controller import controller_target
from ..processors.human import PicoHumanPreprocessor, prepare_pn, prepare_hand
from .performance import PerformanceLog


def body_worker(config, source, prepared_output, results, stop, status):
    perf = PerformanceLog.from_config("body", config)
    try:
        from ..processors.body import create_body_processor
        processor = create_body_processor(config)
        if config.source_kind in ("pn", "pnlink"):
            def prepare(frame):
                return prepare_pn(frame, config.pn.get("body", {}))
        else:
            prepare = PicoHumanPreprocessor(config.body).process
        status.put(("ready", f"{config.source_kind} body ready"))
        sequence = -1
        next_dispatch_ns = 0
        minimum_period_ns = processor.minimum_period_ns
        while not stop.is_set():
            perf.report()
            remaining = next_dispatch_ns - time.monotonic_ns()
            if remaining > 0 and stop.wait(remaining / 1e9):
                break
            # Take the latest frame after the rate wait; intermediate PN
            # frames coalesce instead of queuing stale IK work.
            frame = source.get()
            if frame is None or frame.sequence <= sequence:
                # A bounded wait also observes stop if the source has exited.
                source.wait(0.05)
                continue
            sequence = frame.sequence
            if not frame.valid or not 0 <= time.monotonic_ns()-frame.received_ns <= config.timeout_ns["body"]:
                prepared_output.put(None)
                continue
            prepared = None
            try:
                started = time.monotonic_ns()
                next_dispatch_ns = started + minimum_period_ns
                prepared = prepare(frame)
                prepared_output.put(prepared)
                perf.sample("prepare", duration_ns=time.monotonic_ns()-started)
                started = time.monotonic_ns()
                result = processor.process(prepared)
                perf.sample("solve", duration_ns=time.monotonic_ns()-started)
            except Exception as exc:
                if prepared is None:
                    prepared_output.put(None)
                result = TargetCandidate(frame, time.monotonic_ns(), None, f"{type(exc).__name__}: {exc}")
            results.put(result)
            perf.sample("result" if result.target is not None else "error",
                        duration_ns=result.completed_ns-frame.received_ns)
    except BaseException as exc:
        status.put(("error", f"{type(exc).__name__}: {exc}"))


def hand_worker(config, side, source, prepared_output, results, stop, status):
    perf = PerformanceLog.from_config(side, config)
    try:
        settings = config.controller[side]
        processor = None
        if config.hand_mode == "skeleton":
            from ..processors.hands import RPHandRetargeter
            processor = RPHandRetargeter(side, config.hand_dexpilot_config)
        else:
            controller_target((0, 0), settings)
        status.put(("ready", f"{side} {config.hand_mode} ready"))
        sequence = -1
        generation = None
        last_received = None
        while not stop.is_set():
            perf.report()
            now = time.monotonic_ns()
            if processor is not None and last_received is not None and now-last_received > config.timeout_ns[side]:
                processor.reset()
                last_received = None
            frame = source.get()
            if frame is None or frame.sequence <= sequence:
                stop.wait(config.worker_poll_s)
                continue
            sequence = frame.sequence
            started = time.monotonic_ns()
            prepared = None
            try:
                if processor is not None and frame.generation != generation:
                    processor.reset()
                    generation = frame.generation
                if not frame.valid:
                    prepared_output.put(None)
                    target = None
                    if processor is not None:
                        processor.reset()
                        last_received = None
                elif config.hand_mode == "skeleton":
                    if not 0 <= time.monotonic_ns()-frame.received_ns <= config.timeout_ns[side]:
                        raise ValueError("hand input expired")
                    prepared = prepare_hand(frame, config.pn.get("hands", {}))
                    prepared_output.put(prepared)
                    perf.sample("prepare", duration_ns=time.monotonic_ns()-started)
                    points = tuple(prepared.values[i:i + 3] for i in range(0, len(prepared.values), 3))
                    started = time.monotonic_ns()
                    angles = processor.solve(points)
                    if time.monotonic_ns()-frame.received_ns > config.timeout_ns[side]:
                        raise ValueError("hand input expired during solve")
                    target = HandTarget(processor.mapping.to_counts(angles))
                    last_received = frame.received_ns
                else:
                    target = controller_target(frame.values, settings)
                result = TargetCandidate(frame, time.monotonic_ns(), target, frame.reason if not frame.valid else "")
            except Exception as exc:
                if prepared is None:
                    prepared_output.put(None)
                if processor is not None:
                    processor.reset()
                    last_received = None
                result = TargetCandidate(frame, time.monotonic_ns(), None, str(exc))
            results.put(result)
            if result.target is not None:
                perf.sample("solve", duration_ns=result.completed_ns-started)
            perf.sample("result" if result.target is not None else "error",
                        duration_ns=result.completed_ns-frame.received_ns)
    except BaseException as exc:
        status.put(("error", f"{type(exc).__name__}: {exc}"))
