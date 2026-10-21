"""Worker entry points; native dependencies are created in their owner process."""

import time

from ..contracts.frames import HAND_POINTS_SIZE, TargetCandidate
from ..contracts.targets import HandTarget
from ..processors.controller import controller_target


def body_worker(config, source, results, stop, status):
    try:
        from ..processors.body import BodyProcessor
        processor = BodyProcessor(config.gmr, config.preview.stand.joint_names)
        status.put(("ready", "GMR ready"))
        sequence = -1
        while not stop.is_set():
            prepared = source.get()
            if prepared is None or prepared.frame.sequence <= sequence:
                stop.wait(config.worker_poll_s)
                continue
            frame = prepared.frame
            sequence = frame.sequence
            if not frame.valid or time.monotonic_ns()-frame.received_ns > config.timeout_ns["body"]:
                continue
            try:
                target = processor.process(prepared)
                result = TargetCandidate(
                    frame,
                    time.monotonic_ns(),
                    target,
                    scaled=processor.scaled,
                    robot_fk=processor.robot_fk,
                    human=prepared.points,
                )
            except Exception as exc:
                result = TargetCandidate(frame, time.monotonic_ns(), None, f"{type(exc).__name__}: {exc}")
            results.put(result)
    except BaseException as exc:
        status.put(("error", f"{type(exc).__name__}: {exc}"))


def hand_worker(config, side, source, results, stop, status):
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
            now = time.monotonic_ns()
            if processor is not None and last_received is not None and now-last_received > config.timeout_ns[side]:
                processor.reset()
                last_received = None
            frame = source.get()
            if frame is None or frame.sequence <= sequence:
                stop.wait(config.worker_poll_s)
                continue
            sequence = frame.sequence
            try:
                if processor is not None and frame.generation != generation:
                    processor.reset()
                    generation = frame.generation
                if not frame.valid:
                    target = None
                    if processor is not None:
                        processor.reset()
                        last_received = None
                elif config.hand_mode == "skeleton":
                    if not 0 <= time.monotonic_ns()-frame.received_ns <= config.timeout_ns[side]:
                        raise ValueError("hand input expired")
                    if len(frame.values) != HAND_POINTS_SIZE:
                        raise ValueError(f"expected {HAND_POINTS_SIZE} hand values")
                    points = tuple(frame.values[i:i + 3] for i in range(0, HAND_POINTS_SIZE, 3))
                    angles = processor.solve(points)
                    if time.monotonic_ns()-frame.received_ns > config.timeout_ns[side]:
                        raise ValueError("hand input expired during solve")
                    target = HandTarget(processor.mapping.to_counts(angles))
                    last_received = frame.received_ns
                else:
                    target = controller_target(frame.values, settings)
                result = TargetCandidate(frame, time.monotonic_ns(), target, frame.reason if not frame.valid else "")
            except Exception as exc:
                if processor is not None:
                    processor.reset()
                    last_received = None
                result = TargetCandidate(frame, time.monotonic_ns(), None, str(exc))
            results.put(result)
    except BaseException as exc:
        status.put(("error", f"{type(exc).__name__}: {exc}"))
