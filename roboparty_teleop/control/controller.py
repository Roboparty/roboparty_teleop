"""Transport-independent command dispatcher and status model for the control API."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
import math
import sys
import threading
import time
from typing import Any
import uuid

from ..runtime.supervisor import STOP_HELD
from ..runtime.supervisor_worker import PN_BUSY, PUBLISH_DISABLED
from . import protocol as P

_BUTTONS = ("primary", "secondary", "axis_click")
_SIDES = ("left", "right")
_MAX_PENDING_EVENTS = 256


def _reply(
    request_id: Any,
    code: str,
    message: str = "",
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "v": P.PROTOCOL_VERSION,
        "id": request_id,
        "ok": code == P.OK,
        "code": code,
        "message": message,
        "result": dict(result or {}),
    }


def _button_level(frame: Any, side: str, name: str) -> bool | None:
    controller = (getattr(frame, "controllers", None) or {}).get(side)
    if controller is None:
        return None
    if isinstance(controller, Mapping):
        for key in (f"{name}_button", name):
            if key in controller:
                value = controller[key]
                return None if value is None else bool(value)
        return None
    value = getattr(controller, name, None)
    return None if value is None else bool(value)


class TeleopController:
    """Apply control commands to a :class:`SupervisedOutputWorker`.

    The controller owns no sockets. :class:`ControlServer` feeds it requests
    and drains its events; tests can drive it directly.
    """

    def __init__(
        self,
        worker: Any,
        *,
        source: str,
        launch_id: str | None = None,
        build: Mapping[str, Any] | None = None,
        clock: Callable[[], float] = time.time,
        lease_timeout_s: float = 0.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        lease_timeout_s = float(lease_timeout_s)
        if not math.isfinite(lease_timeout_s) or lease_timeout_s < 0:
            raise ValueError("lease_timeout_s must be finite and >= 0")
        self.worker = worker
        self.source = str(source)
        self.launch_id = launch_id
        self.build = dict(build or {})
        self._clock = clock
        self._monotonic = monotonic
        self.boot_id = uuid.uuid4().hex
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=_MAX_PENDING_EVENTS)
        self._buttons: dict[tuple[str, str], bool] = {}
        self._last_command: dict[str, Any] | None = None
        self._changed = threading.Event()
        self._changed.set()
        # Control lease. ``_lease_lock`` is held across the gate check and the
        # worker call so a grant can never race an expiry.
        self.lease_timeout_s = lease_timeout_s
        self._lease_lock = threading.RLock()
        self._lease_token: str | None = None
        self._lease_deadline = 0.0
        self._lease_expired_count = 0
        if self.lease_enabled:
            self.worker.check_lease = self.tick_lease

    @property
    def lease_enabled(self) -> bool:
        return self.lease_timeout_s > 0

    # ------------------------------------------------------------ commands
    def handle(self, request: Any) -> dict[str, Any]:
        if not isinstance(request, Mapping):
            return _reply(None, P.BAD_REQUEST, "request must be a JSON object")
        request_id = request.get("id")
        version = request.get("v", P.PROTOCOL_VERSION)
        if type(version) is not int or version != P.PROTOCOL_VERSION:
            return _reply(
                request_id, P.BAD_REQUEST, f"unsupported protocol version {version!r}"
            )
        command = request.get("cmd")
        args = request.get("args", {})
        if not isinstance(args, Mapping):
            return _reply(request_id, P.BAD_REQUEST, "args must be a JSON object")
        if (self.launch_id and command not in ("ping", "status", "restore")) or "boot_id" in request:
            if request.get("boot_id") != self.boot_id:
                return _reply(request_id, P.BAD_REQUEST, "wrong teleop instance")
        if not isinstance(command, str):
            return _reply(request_id, P.BAD_REQUEST, "cmd must be a string")
        handler = getattr(self, f"_cmd_{command}", None) if command in P.COMMANDS else None
        if handler is None:
            return _reply(request_id, P.UNKNOWN_COMMAND, f"unknown command {command!r}")
        try:
            code, message, result = handler(args)
        except Exception as exc:  # pragma: no cover - defensive
            code, message, result = P.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}", {}
        if command not in {"ping", "status"} and not (
            # Heartbeats would flood the event stream and status republishes.
            command == "lease" and args.get("action") == "renew" and code == P.OK
        ):
            record = {
                "id": request_id,
                "cmd": command,
                "code": code,
                "wall_time": self._clock(),
            }
            with self._lock:
                self._last_command = record
            self._emit({"type": "command", **record, "message": message})
            self._changed.set()
        return _reply(request_id, code, message, result)

    def _cmd_ping(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        del args
        return P.OK, "pong", {"boot_id": self.boot_id}

    def _cmd_status(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        del args
        return P.OK, "", self.snapshot()

    def _cmd_follow(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        with self._lease_lock:
            refused = self._lease_gate(args)
            if refused is not None:
                return refused
            error = self.worker.request_follow()
        if error is None:
            return P.OK, "follow requested", {"mode": self.worker.mode()}
        if error == PUBLISH_DISABLED:
            return P.PUBLISH_DISABLED, error, {}
        if error == STOP_HELD:
            return P.STOP_HELD, error, {}
        if error == PN_BUSY:
            return P.PN_BUSY, error, {}
        return P.NO_FRESH_FRAME, error, {}

    def _cmd_restore(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        del args
        self.worker.request_restore()
        return P.OK, "restoring to stand", {"mode": self.worker.mode()}

    def _cmd_publish(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        enabled = args.get("enabled")
        if type(enabled) is not bool:
            return P.BAD_REQUEST, "publish requires boolean args.enabled", {}
        if not enabled:
            # Withdrawing E never needs the lease.
            state = self.worker.set_publish_enabled(False)
            return P.OK, f"publish {state}", {"publish": state}
        with self._lease_lock:
            refused = self._lease_gate(args)
            if refused is not None:
                return refused
            state = self.worker.set_publish_enabled(True)
        if state != "on":
            return P.NOT_IN_STAND, "returning to stand", {"publish": state}
        return P.OK, f"publish {state}", {"publish": state}

    def _cmd_input_lock(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        locked = args.get("locked")
        if type(locked) is not bool:
            return P.BAD_REQUEST, "input_lock requires boolean args.locked", {}
        if not locked:
            with self._lease_lock:
                refused = self._lease_gate(args)
                if refused is not None:
                    return refused
                self.worker.set_input_lock(False)
        else:
            self.worker.set_input_lock(True)
        return P.OK, "input locked" if locked else "input unlocked", {"input_lock": locked}

    # --------------------------------------------------------------- lease
    def _cmd_lease(self, args: Mapping[str, Any]) -> tuple[str, str, dict]:
        if not self.lease_enabled:
            return (
                P.UNSUPPORTED,
                "control lease is disabled (control.lease_timeout_ms: 0)",
                {"enabled": False},
            )
        action = args.get("action")
        if action not in P.LEASE_ACTIONS:
            return P.BAD_REQUEST, f"lease requires args.action in {list(P.LEASE_ACTIONS)}", {}
        token = args.get("token")
        if not isinstance(token, str) or not 0 < len(token) <= P.LEASE_TOKEN_MAX_LEN:
            return (
                P.BAD_REQUEST,
                f"lease requires a non-empty string args.token (<= {P.LEASE_TOKEN_MAX_LEN} chars)",
                {},
            )
        with self._lease_lock:
            now = self._monotonic()
            self._expire_locked(now)
            held = self._lease_token is not None and self._lease_token == token
            if action == "acquire":
                if held:
                    self._lease_deadline = now + self.lease_timeout_s
                    return P.OK, "lease renewed", self._lease_result_locked(now)
                if self._lease_token is not None:
                    return P.LEASE_REQUIRED, "a different controller holds the lease", {}
                publish = self._revoke_locked(None)
                self._lease_token = token
                self._lease_deadline = now + self.lease_timeout_s
                self._changed.set()
                return (
                    P.OK,
                    "lease acquired",
                    {**self._lease_result_locked(now), "publish": publish,
                     "took_over": False},
                )
            if not held:
                return (
                    P.LEASE_REQUIRED,
                    "lease not held by this token",
                    {},
                )
            if action == "renew":
                self._lease_deadline = now + self.lease_timeout_s
                return P.OK, "lease renewed", self._lease_result_locked(now)
            self._lease_token = None
            publish = self._revoke_locked("released")
            self._changed.set()
            return P.OK, "lease released", {"active": False, "publish": publish}

    def _lease_gate(self, args: Mapping[str, Any]) -> tuple[str, str, dict] | None:
        """Refuse a grant unless it carries the live lease token (caller holds the lock)."""

        if not self.lease_enabled:
            return None
        self._expire_locked(self._monotonic())
        token = args.get("token")
        if self._lease_token is not None and isinstance(token, str) and token == self._lease_token:
            return None
        return (
            P.LEASE_REQUIRED,
            "a control lease is required: acquire it and pass args.token",
            {},
        )

    def tick_lease(self) -> bool:
        """Expire an overdue lease. Called by the server loop; True if it expired now."""

        if not self.lease_enabled:
            return False
        with self._lease_lock:
            return self._expire_locked(self._monotonic())

    def _expire_locked(self, now: float) -> bool:
        if self._lease_token is None or now < self._lease_deadline:
            return False
        self._lease_token = None
        self._lease_expired_count += 1
        self._revoke_locked("expired")
        return True

    def _revoke_locked(self, reason: str | None) -> str:
        """Withdraw E like ``publish enabled=false``: blend to stand, then close."""

        self.worker.set_input_lock(True)
        state = self.worker.set_publish_enabled(False)
        if reason is not None:
            print(
                f"[control] lease {reason}: publish permission E -> {state} "
                "(returning to stand; the next holder must grant E again)",
                file=sys.stderr,
                flush=True,
            )
            self._emit(
                {
                    "type": "lease",
                    "state": reason,
                    "publish": state,
                    "wall_time": self._clock(),
                }
            )
            self._changed.set()
        return state

    def _lease_result_locked(self, now: float) -> dict[str, Any]:
        return {
            "active": True,
            "timeout_ms": self.lease_timeout_s * 1000.0,
            "remaining_ms": max(0.0, (self._lease_deadline - now) * 1000.0),
        }

    def lease_snapshot(self) -> dict[str, Any]:
        if not self.lease_enabled:
            return {"enabled": False}
        with self._lease_lock:
            now = self._monotonic()
            active = self._lease_token is not None and now < self._lease_deadline
            return {
                "enabled": True,
                "active": active,
                "timeout_ms": self.lease_timeout_s * 1000.0,
                "remaining_ms": (
                    max(0.0, (self._lease_deadline - now) * 1000.0) if active else None
                ),
                "expired_count": self._lease_expired_count,
            }

    # -------------------------------------------------------------- status
    def snapshot(self) -> dict[str, Any]:
        timestamp = time.monotonic()
        state = self.worker.control_snapshot()
        health = state.health
        with self._lock:
            last_command = None if self._last_command is None else dict(self._last_command)
        return {
            "schema": P.STATUS_SCHEMA,
            "monotonic_s": timestamp,
            "boot_id": self.boot_id,
            "wall_time": self._clock(),
            "mode": state.mode,
            "released": state.released,
            "in_stand": state.in_stand,
            "publish": state.publish,
            "input_lock": state.input_lock,
            "source": self.source,
            "reference": {
                "state": health.state.value,
                "fresh": state.fresh,
                "age_ms": health.age_ms,
                "rate_hz": health.rate_hz,
                "sequence": health.sequence,
            },
            "launch_id": self.launch_id,
            "hands": state.hands,
            "lease": self.lease_snapshot(),
            "last_command": last_command,
            "build": dict(self.build),
        }

    def status_changed(self) -> bool:
        """Return and clear the 'publish a snapshot now' flag."""

        if self._changed.is_set():
            self._changed.clear()
            return True
        return False

    # -------------------------------------------------------------- events
    def observe_source_frame(self, frame: Any) -> None:
        """Turn raw PICO controller samples into button edge events.

        Events carry the *raw* level regardless of ``input_lock`` so the
        consumer (robodata) can bind keys such as B/Y itself.
        """

        if frame is None:
            return
        edges = []
        with self._lock:
            for side in _SIDES:
                for button in _BUTTONS:
                    level = _button_level(frame, side, button)
                    if level is None:
                        continue
                    key = (side, button)
                    previous = self._buttons.get(key)
                    self._buttons[key] = level
                    # Do not interpret a held A at connection as a new start.
                    if previous is None and (not level or (self.lease_enabled and key == ("right", "primary"))):
                        continue
                    if (self.lease_enabled and key == ("right", "primary") and level
                            and self._buttons.get(("left", "primary"))):
                        continue  # Simultaneous X consumes A, even if delivery is delayed.
                    if previous != level:
                        edges.append((side, button, level))
        for side, button, level in edges:
            self._emit(
                {
                    "type": "button",
                    "origin": "pico",
                    "side": side,
                    "button": button,
                    "pressed": level,
                    "wall_time": self._clock(),
                }
            )

    def _emit(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._events.append({
                "schema": P.EVENT_SCHEMA, "boot_id": self.boot_id,
                "monotonic_s": time.monotonic(), **event,
            })

    def drain_events(self) -> list[dict[str, Any]]:
        with self._lock:
            events = list(self._events)
            self._events.clear()
        return events

    def mark_changed(self) -> None:
        self._changed.set()
