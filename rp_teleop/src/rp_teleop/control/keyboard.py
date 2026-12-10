"""Terminal input with restoration on stop; redirected stdin is supported."""

import os
import queue
import select
import sys
import termios
import time
import tty

from ..contracts.frames import ControlEvent
from .console import KEYBOARD_ACTIONS

BRIDGE_ACTIONS = {"{": "HW_LOCK", "}": "HW_UNLOCK"}


def keyboard_worker(events, stop):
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
                char = chr(value)
                action = ("STOP" if value in (27, 3)
                          else KEYBOARD_ACTIONS.get(char.upper()) or BRIDGE_ACTIONS.get(char))
                if action is None:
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
