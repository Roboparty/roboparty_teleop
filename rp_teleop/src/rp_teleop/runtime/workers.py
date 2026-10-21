"""Worker entry points; native dependencies are created in their owner process."""

import time

from ..contracts.frames import TargetCandidate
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
        controller_target((0, 0), settings)
        status.put(("ready", f"{side} controller ready"))
        sequence = -1
        while not stop.is_set():
            frame = source.get()
            if frame is None or frame.sequence <= sequence:
                stop.wait(config.worker_poll_s)
                continue
            sequence = frame.sequence
            try:
                target = controller_target(frame.values, settings) if frame.valid else None
                result = TargetCandidate(frame, time.monotonic_ns(), target, frame.reason if not frame.valid else "")
            except Exception as exc:
                result = TargetCandidate(frame, time.monotonic_ns(), None, str(exc))
            results.put(result)
    except BaseException as exc:
        status.put(("error", f"{type(exc).__name__}: {exc}"))
