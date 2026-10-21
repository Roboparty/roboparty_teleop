"""Minimal DJ-06 Linux evdev direction input."""

import contextlib
import fcntl
import os
from pathlib import Path
import queue
import selectors
import struct
import time

from ..contracts.frames import ControlEvent

EVENT = struct.Struct("@llHHi")
EVIOCGRAB = 0x40044590
KEY_ACTIONS = {114: "UP", 115: "DOWN", 113: "LEFT", 116: "RIGHT"}


class GestureDecoder:
    """Decode one DJ-06 touch contact at SYN_REPORT boundaries."""

    def __init__(self, swipe_threshold=120, tap_threshold=60):
        self.swipe_threshold = swipe_threshold
        self.tap_threshold = tap_threshold
        self.x = self.y = None
        self.start = None
        self.active = False
        self.dropped = False

    def feed(self, kind, code, value):
        if kind == 0 and code == 3:  # SYN_DROPPED
            self.x = self.y = self.start = None
            self.active = False
            self.dropped = True
            return None
        if self.dropped:
            if kind == 0 and code == 0:  # SYN_REPORT
                self.dropped = False
            return None
        if kind == 3:
            if code == 53:
                self.x = value
            elif code == 54:
                self.y = value
            elif code == 57:
                if value >= 0:
                    self.active = True
                    self.start = None
                elif self.active and self.start is not None:
                    dx, dy = self.x - self.start[0], self.y - self.start[1]
                    self.active = False
                    self.start = None
                    if max(abs(dx), abs(dy)) >= self.swipe_threshold:
                        return ("RIGHT" if dx > 0 else "LEFT") if abs(dx) > abs(dy) else ("UP" if dy > 0 else "DOWN")
                    if max(abs(dx), abs(dy)) <= self.tap_threshold:
                        return "CONFIRM"
        elif kind == 0 and code == 0 and self.active and self.start is None:
            if self.x is not None and self.y is not None:
                self.start = (self.x, self.y)
        return None


def find_devices(address):
    result = []
    for entry in sorted(Path("/sys/class/input").glob("event*")):
        try:
            unique = (entry / "device/uniq").read_text().strip()
        except OSError:
            continue
        if unique.lower() == address.lower():
            result.append(Path("/dev/input") / entry.name)
    return result


def map_direction(direction, mapping):
    return mapping.get(direction.upper())


def dj06_worker(config, events, stop):
    address = config.get("address", "")
    if not address:
        print("[dj06] disabled: no address configured", flush=True)
        return
    paths = find_devices(address)
    if not paths:
        print(f"[dj06] device not found: {address}", flush=True)
        return
    selector = selectors.DefaultSelector()
    opened = []
    sequence = 0
    try:
        for path in paths:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                fcntl.ioctl(fd, EVIOCGRAB, 1)
                selector.register(fd, selectors.EVENT_READ)
                opened.append(fd)
            except OSError as exc:
                print(f"[dj06] cannot open {path}: {exc}", flush=True)
        if not opened:
            return
        print(f"[dj06] connected address={address}", flush=True)
        buffers = {fd: bytearray() for fd in opened}
        gestures = {fd: GestureDecoder() for fd in opened}
        while not stop.is_set():
            for ready, _ in selector.select(0.1):
                fd = ready.fd
                try:
                    data = os.read(fd, EVENT.size * 32)
                except (BlockingIOError, OSError):
                    continue
                if not data:
                    print("[dj06] device disconnected", flush=True)
                    return
                buffers[fd].extend(data)
                while len(buffers[fd]) >= EVENT.size:
                    _, _, kind, code, value = EVENT.unpack(buffers[fd][:EVENT.size])
                    del buffers[fd][:EVENT.size]
                    direction = None
                    if kind == 1 and value == 1 and code in KEY_ACTIONS:
                        direction = KEY_ACTIONS[code]
                    elif kind == 3 or (kind == 0 and code in (0, 3)):
                        direction = gestures[fd].feed(kind, code, value)
                    if not direction or direction == "CONFIRM":
                        continue
                    action = map_direction(direction, config.get("mapping", {}))
                    if not action:
                        continue
                    sequence += 1
                    event = ControlEvent(action, "dj06", sequence, time.monotonic_ns())
                    try:
                        events.put_nowait(event)
                    except queue.Full:
                        stop.set()
                        return
                    print(f"[control-received] source=dj06 direction={direction} action={action}", flush=True)
    finally:
        for fd in opened:
            with contextlib.suppress(OSError):
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            with contextlib.suppress(OSError):
                os.close(fd)
        selector.close()
