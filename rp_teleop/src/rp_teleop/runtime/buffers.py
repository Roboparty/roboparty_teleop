"""Bounded latest delivery. Shared mailboxes only deserialize our own children."""

import pickle
import threading
import time


class StopSignal:
    """One-way shared byte flag, polled without a crash-sensitive Event lock.

    All writers only change 0 to 1. In particular, terminating a native worker
    must not strand a multiprocessing.Condition lock used by every other lane.
    """

    def __init__(self, context):
        self._flag = context.RawValue("b", 0)

    def set(self):
        self._flag.value = 1

    def is_set(self):
        return bool(self._flag.value)

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic()+timeout
        while not self.is_set():
            remaining = 0.005 if deadline is None else min(0.005, deadline-time.monotonic())
            if remaining <= 0:
                break
            time.sleep(remaining)
        return self.is_set()


class Latest:
    def __init__(self):
        self._lock = threading.Lock()
        self._value = None

    def put(self, value):
        with self._lock:
            self._value = value

    def get(self):
        with self._lock:
            return self._value


class SharedLatest:
    """One fixed-capacity byte slot, without Queue feeder threads or backlog.

    Lock acquisition is bounded even if a native worker dies in its critical
    section. Consumers retain their last sample, which expires independently.
    """

    def __init__(self, context, capacity=32768, *, notify=False):
        self._data = context.RawArray("B", capacity)
        self._size = context.RawValue("i", 0)
        self._lock = context.Lock()
        self._notification = context.BoundedSemaphore(1) if notify else None
        if self._notification is not None:
            self._notification.acquire()

    def put(self, value):
        data = pickle.dumps(value, protocol=5)
        if len(data) > len(self._data):
            raise ValueError("Latest mailbox capacity exceeded")
        if not self._lock.acquire(timeout=0.002):
            return False
        try:
            self._data[:len(data)] = data
            self._size.value = len(data)
        finally:
            self._lock.release()
        if self._notification is not None:
            # Coalesce notifications just as the data slot coalesces frames.
            try:
                self._notification.release()
            except ValueError:
                pass
        return True

    def wait(self, timeout):
        if self._notification is None:
            raise RuntimeError("Mailbox notifications are not enabled")
        return self._notification.acquire(timeout=timeout)

    def get(self):
        if not self._lock.acquire(timeout=0.002):
            return None
        try:
            data = bytes(self._data[:self._size.value])
        finally:
            self._lock.release()
        return pickle.loads(data) if data else None
