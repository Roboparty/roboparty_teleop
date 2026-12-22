"""Keyboard A/X overlay for the same primary-button edges as the PICO pads."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import select
import signal
import sys
import threading
from typing import Any, TextIO


class KeyboardButtons:
    """A = right primary (start / re-arm), X = left primary (stop).

    A tap is released, pressed, then released so Supervisor and deploy policy
    see the same rising edge they get from a gamepad tap.
    """

    def __init__(
        self, on_change: Callable[[], None] | None = None, *, reference_only: bool = False
    ) -> None:
        self.on_change = on_change
        self.reference_only = reference_only
        self.commands: Mapping[str, Callable[[], Any]] = {}
        self.command_help = ""
        self._lock = threading.Lock()
        self._right = False
        self._left = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restore_tty: Callable[[], None] | None = None

    @property
    def right_primary(self) -> bool:
        with self._lock:
            return self._right

    @property
    def left_primary(self) -> bool:
        with self._lock:
            return self._left

    def set_right_primary(self, pressed: bool) -> None:
        self._set("_right", pressed)

    def set_left_primary(self, pressed: bool) -> None:
        self._set("_left", pressed)

    def pulse_right_primary(self) -> None:
        self.set_right_primary(False)
        self.set_right_primary(True)
        self.set_right_primary(False)

    def pulse_left_primary(self) -> None:
        self.set_left_primary(False)
        self.set_left_primary(True)
        self.set_left_primary(False)

    def handle_key(self, key: str) -> bool:
        """Map one character onto the matching pad primary. Return True if used."""

        if key.lower() == "a":
            self.pulse_right_primary()
            return True
        if key.lower() == "x":
            self.pulse_left_primary()
            return True
        command = self.commands.get(key.lower())
        if command is not None:
            command()
            return True
        return False

    def start(self, stdin: TextIO | None = None) -> None:
        stream = sys.stdin if stdin is None else stdin
        if self._thread is not None and self._thread.is_alive():
            return
        if not hasattr(stream, "isatty") or not stream.isatty():
            return
        try:
            import termios
            import tty
        except ImportError:
            return
        try:
            fd = stream.fileno()
            original = termios.tcgetattr(fd)
        except (OSError, termios.error, ValueError):
            return

        def restore() -> None:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, original)
            except (OSError, termios.error, ValueError):
                pass

        self._restore_tty = restore
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run_tty,
            args=(stream, tty.setcbreak),
            name="teleop-keyboard",
            daemon=True,
        )
        self._thread.start()
        print(
            ("Keyboard: A resume reference output, X pause reference output; "
             "robot policy is controlled by PICO Y / A+B / A / X / B"
             if self.reference_only else
             "Keyboard: A start, X stop (same as PICO right/left primary)"),
            file=sys.stderr,
        )
        if self.command_help:
            print(self.command_help, file=sys.stderr)

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=0.5)
        self._thread = None
        restore = self._restore_tty
        self._restore_tty = None
        if restore is not None:
            restore()

    stop = close

    def _set(self, field: str, pressed: bool) -> None:
        pressed = bool(pressed)
        with self._lock:
            if getattr(self, field) is pressed:
                return
            setattr(self, field, pressed)
        callback = self.on_change
        if callback is not None:
            callback()

    def _run_tty(self, stream: TextIO, setcbreak: Callable[[int], Any]) -> None:
        fd = stream.fileno()
        try:
            setcbreak(fd)
            while not self._stop.is_set():
                ready, _, _ = select.select([stream], [], [], 0.05)
                if self._stop.is_set():
                    break
                if not ready:
                    continue
                key = stream.read(1)
                if not key:
                    continue
                if key == "\x03":
                    signal.raise_signal(signal.SIGINT)
                    continue
                self.handle_key(key)
        finally:
            restore = self._restore_tty
            self._restore_tty = None
            if restore is not None:
                restore()
