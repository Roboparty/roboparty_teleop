"""Own child process groups; a failed optional worker does not kill its peers."""

import os
import signal
import subprocess
import threading
import time


def run_processes(commands, *, critical=(), env=None):
    stop = threading.Event()
    handlers = {}
    children = {}
    result = 0

    def interrupted(signum, _frame):
        nonlocal result
        result = 128 + signum
        stop.set()

    def send(child, signum):
        try:
            os.killpg(child.pid, signum)
        except ProcessLookupError:
            pass

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            handlers[signum] = signal.signal(signum, interrupted)
        for name, command in commands.items():
            if stop.is_set():
                break
            children[name] = subprocess.Popen(command, env=env, start_new_session=True)
        pending = set(children)
        while pending and not stop.wait(0.05):
            for name in tuple(pending):
                code = children[name].poll()
                if code is None:
                    continue
                pending.remove(name)
                print(f"{name} exited ({code}); automatic restart disabled", flush=True)
                if code:
                    result = code if code >= 0 else 128 - code
                if name in critical:
                    stop.set()
                    break
    finally:
        for signum, timeout in ((signal.SIGINT, 3.0), (signal.SIGTERM, 2.0)):
            for child in children.values():
                send(child, signum)
            deadline = time.monotonic() + timeout
            for child in children.values():
                try:
                    child.wait(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
        for child in children.values():
            send(child, signal.SIGKILL)
            child.wait()
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
    return result
