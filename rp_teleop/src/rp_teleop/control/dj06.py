"""DJ-06 Linux evdev buttons and touch gestures."""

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


class GestureDecoder:
    """Decode one DJ-06 touch contact at SYN_REPORT boundaries."""

    def __init__(self, swipe_threshold=120, tap_threshold=60, *, invert_x=False, invert_y=False):
        self.swipe_threshold = swipe_threshold
        self.tap_threshold = tap_threshold
        self.invert_x, self.invert_y = invert_x, invert_y
        self.x = self.y = None
        self.start = None
        self.begin = self.end = False
        self.max_distance = 0
        self.dropped = False

    def feed(self, kind, code, value):
        if kind == 0 and code == 3:  # SYN_DROPPED
            self.x = self.y = self.start = None
            self.begin = self.end = False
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
                    self.begin = True
                else:
                    self.end = True
        if kind != 0 or code != 0:
            return None
        # Evaluate the complete frame, including coordinates reported after release.
        if self.begin:
            self.start = (self.x, self.y) if self.x is not None and self.y is not None else None
            self.max_distance = 0
        direction = None
        if self.start is not None:
            dx, dy = self.x - self.start[0], self.y - self.start[1]
            self.max_distance = max(self.max_distance, abs(dx), abs(dy))
            if self.end:
                if self.invert_x:
                    dx = -dx
                if self.invert_y:
                    dy = -dy
                if max(abs(dx), abs(dy)) >= self.swipe_threshold:
                    direction = (("RIGHT" if dx > 0 else "LEFT") if abs(dx) > abs(dy)
                                 else ("UP" if dy > 0 else "DOWN"))
                elif self.max_distance <= self.tap_threshold:
                    direction = "CONFIRM"
        if self.end:
            self.start = None
        self.begin = self.end = False
        return direction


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
            fd = None
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                fcntl.ioctl(fd, EVIOCGRAB, 1)
                selector.register(fd, selectors.EVENT_READ)
                opened.append(fd)
            except OSError as exc:
                if fd is not None:
                    os.close(fd)
                print(f"[dj06] cannot open {path}: {exc}", flush=True)
        if not opened:
            return
        print(f"[dj06] connected address={address}", flush=True)
        mapping = config.get("mapping", {})
        buttons = config["buttons"]
        print(f"[dj06] buttons={buttons}; swipes={mapping}", flush=True)
        buffers = {fd: bytearray() for fd in opened}
        gestures = {fd: GestureDecoder(invert_x=config.get("swipe_invert_x", False),
                                      invert_y=config.get("swipe_invert_y", False)) for fd in opened}
        while not stop.is_set():
            for ready, _ in selector.select(0.1):
                fd = ready.fd
                try:
                    data = os.read(fd, EVENT.size * 32)
                except BlockingIOError:
                    continue
                except OSError as exc:
                    print(f"[dj06] device read failed: {exc}; keyboard remains available", flush=True)
                    return
                if not data:
                    print("[dj06] device disconnected", flush=True)
                    return
                buffers[fd].extend(data)
                while len(buffers[fd]) >= EVENT.size:
                    _, _, kind, code, value = EVENT.unpack(buffers[fd][:EVENT.size])
                    del buffers[fd][:EVENT.size]
                    action = None
                    if kind == 1 and value == 1 and not gestures[fd].dropped:
                        action = buttons.get(code)
                        control = f"button={code}"
                    elif kind == 3 or (kind == 0 and code in (0, 3)):
                        direction = gestures[fd].feed(kind, code, value)
                        if direction and direction != "CONFIRM":
                            action = mapping.get(direction)
                            control = f"direction={direction}"
                    if not action:
                        continue
                    sequence += 1
                    event = ControlEvent(action, "dj06", sequence, time.monotonic_ns())
                    try:
                        events.put_nowait(event)
                    except queue.Full:
                        stop.set()
                        return
                    print(f"[control-received] source=dj06 {control} action={action}", flush=True)
    finally:
        for fd in opened:
            with contextlib.suppress(OSError):
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            with contextlib.suppress(OSError):
                os.close(fd)
        selector.close()
