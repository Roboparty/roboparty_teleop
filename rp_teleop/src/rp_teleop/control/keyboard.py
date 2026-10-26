"""Terminal input with restoration on stop; redirected stdin is supported."""

import os
import queue
import select
import sys
import termios
import time
import tty

from ..contracts.frames import ControlEvent


def keyboard_worker(events, stop, source_commands=None):
    try:
        fd = sys.stdin.fileno()
    except (ValueError, OSError):
        return
    previous = termios.tcgetattr(fd) if os.isatty(fd) else None
    sequence = 0
    try:
        if previous is not None:
            tty.setcbreak(fd)
        while not stop.is_set():
            ready, _, _ = select.select([fd], [], [], 0.05)
            if not ready:
                continue
            data = os.read(fd, 64)
            if not data:
                break
            for value in data:
                action = "STOP" if value in (27, 3) else chr(value).upper()
                if source_commands is not None and action in ("N", "F", "C", "R"):
                    try:
                        source_commands.put_nowait(action.lower())
                        print(f"[pn-command] source=keyboard command={action.lower()}", flush=True)
                    except queue.Full:
                        print("[pn-command] queue overflow; stopping", flush=True)
                        stop.set()
                        return
                    continue
                if action not in ("A", "X", "E", "STOP"):
                    continue
                sequence += 1
                if action == "STOP":
                    stop.set()
                try:
                    events.put_nowait(ControlEvent(action, "keyboard", sequence, time.monotonic_ns()))
                    print(f"[control-received] source=keyboard seq={sequence} action={action}", flush=True)
                except queue.Full:
                    print("[control-error] source=keyboard event queue overflow; stopping", flush=True)
                    stop.set()
                    return
    finally:
        if previous is not None:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)
