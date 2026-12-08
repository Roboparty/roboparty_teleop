"""Signal and timeout helpers for Ctrl-C / process teardown."""

from __future__ import annotations

import signal
import sys
import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def restore_default_signals() -> None:
    """Let a later termination signal kill the process without reentering cleanup."""

    # Python only permits signal handler changes on the main thread. Runner
    # integration tests and embedders may own the lifecycle on a worker thread.
    if threading.current_thread() is not threading.main_thread():
        return
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_DFL)


def run_with_timeout(
    fn: Callable[[], T],
    *,
    timeout_s: float,
    name: str = "operation",
) -> bool:
    """Run ``fn`` on a daemon thread and give up if it does not finish.

    Native XRobot ``close()`` can block forever on its feedback thread. Calling
    it on the main thread makes a second Ctrl-C undeliverable until that C call
    returns. ``timeout_s <= 0`` runs ``fn`` on the current thread.
    """

    if timeout_s <= 0:
        fn()
        return True
    done = threading.Event()
    errors: list[BaseException] = []

    def _run() -> None:
        try:
            fn()
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    threading.Thread(target=_run, name=f"{name}-timeout", daemon=True).start()
    if done.wait(timeout_s):
        if errors:
            raise errors[0]
        return True
    print(
        f"{name} blocked for {timeout_s:.1f}s; leaving it in the background.",
        file=sys.stderr,
    )
    return False
