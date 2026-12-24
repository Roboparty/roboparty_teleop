"""Terminal A/X keys: deliberate start and stop requests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import select
import signal
import sys
import threading
from typing import Any, TextIO


class KeyboardButtons:
    """A = start or resume, X = stop.

    A key press is always a deliberate event, so it is reported as a request
    instead of a button level. It works even when the pads send no data.
    """

    def __init__(
        self,
        on_start: Callable[[], Any] | None = None,
        on_stop: Callable[[], Any] | None = None,
        *,
        reference_only: bool = False,
    ) -> None:
        self.on_start = on_start
        self.on_stop = on_stop
        self.reference_only = reference_only
        self.commands: Mapping[str, Callable[[], Any]] = {}
        self.command_help = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restore_tty: Callable[[], None] | None = None

    def press_start(self) -> None:
        if self.on_start is not None:
            self.on_start()

    def press_stop(self) -> None:
        if self.on_stop is not None:
            self.on_stop()

    def handle_key(self, key: str) -> bool:
        """Run the request or command for one character. Return True if used."""

        if key.lower() == "a":
            self.press_start()
            return True
        if key.lower() == "x":
            self.press_stop()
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
             "Keyboard: A start, X stop (same as PICO right A / left X)"),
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
