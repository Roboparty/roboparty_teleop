"""XRobot polling/callback adapter with independent input identities."""

import math
from collections.abc import Mapping
from numbers import Real
import queue
import sys
import threading
import time

from ..contracts.frames import CHANNELS, ControlEvent, SourceFrame
from .pico_hand import canonical_hand_to_points
from ..runtime.performance import PerformanceLog


def canonical_pose(raw):
    values = tuple(float(v) for v in raw)
    if len(values) != 7 or not all(math.isfinite(v) for v in values):
        raise ValueError("XRobot pose requires finite xyz + xyzw")
    x, y, z, qx, qy, qz, qw = values
    norm = math.hypot(qx, qy, qz, qw)
    if norm < 1e-8:
        raise ValueError("Zero XRobot quaternion")
    h = math.sqrt(0.5) / norm
    return (x, -z, y, h*(qw-qx), h*(qx+qw), h*(qy-qz), h*(qz+qy))


class PicoAdapter:
    def __init__(self, mailboxes, events, stop, config):
        self.boxes, self.events, self.stop, self.config = mailboxes, events, stop, config
        self.sequence = dict.fromkeys(CHANNELS, 0)
        self.generation = dict.fromkeys(CHANNELS, 0)
        self.identity = {}
        self.last_seen = {}
        self.last_clock = {}
        self.valid = dict.fromkeys(CHANNELS, False)
        self.buttons = {}
        self.event_sequence = 0
        self.lock = threading.Lock()
        self.error = None
        self.getter_keys = set()
        self.getter_errors = set()
        self.performance = PerformanceLog.from_config("source", config)

    def _emit(self, channel, values, stamp, identity, now, reason=""):
        if identity == self.identity.get(channel):
            return False
        previous = self.last_seen.get(channel)
        if not self.valid[channel] or (previous is not None and now-previous > self.config.timeout_ns[channel]) or (stamp and stamp < self.last_clock.get(channel, 0)):
            self.generation[channel] += 1
        self.valid[channel] = True
        self.identity[channel], self.last_seen[channel], self.last_clock[channel] = identity, now, stamp
        self.sequence[channel] += 1
        self.performance.sample(channel, now=now)
        self.boxes[channel].put(SourceFrame(channel, self.sequence[channel], self.generation[channel],
                                            now, stamp, values, reason=reason))
        return True

    def _invalid(self, channel, now, reason):
        if not self.valid[channel] and channel in self.identity:
            return
        self.valid[channel] = False
        self.identity[channel] = ("invalid",)
        self.generation[channel] += 1
        self.sequence[channel] += 1
        self.boxes[channel].put(SourceFrame(channel, self.sequence[channel], self.generation[channel],
                                            now, 0, (), False, reason))

    def _buttons(self, side, state, now, reset, *, origin="callback"):
        for field in ("primary", "secondary", "axis_click"):
            key = f"{side}_{field}"
            if key not in self.config.buttons or (origin == "callback" and key in self.getter_keys):
                continue
            value = state.get(field + "_button" if field != "axis_click" else field)
            if not isinstance(value, Real) or value not in (0, 1):
                continue
            previous = self.buttons.get(key)
            self.buttons[key] = bool(value)
            if self.config.control_debug and previous != bool(value):
                print(f"[pico-button] input={origin} key={key} previous={previous} pressed={bool(value)}", flush=True)
            if reset or previous is None or previous or not value or key not in self.config.buttons:
                if previous is None and value:
                    print(f"[pico-button] key={key} held at startup; release then press", flush=True)
                continue
            self.event_sequence += 1
            event = ControlEvent(self.config.buttons[key], "pico", self.event_sequence, now)
            if event.action == "STOP":
                self.stop.set()
            try:
                self.events.put_nowait(event)
                print(f"[control-received] source=pico seq={event.sequence} key={key} action={event.action}", flush=True)
            except queue.Full as exc:
                self.stop.set()
                raise RuntimeError("Control event queue overflow") from exc

    def poll_buttons(self, sdk):
        """Use one owner per button: getters when available, callback otherwise.

        Callback snapshots can lag current getters. Mixing both for the same
        key would create false release/press edges and duplicate E toggles.
        """
        names = {"left_primary": "get_X_button", "right_primary": "get_A_button",
                 "left_secondary": "get_Y_button", "right_secondary": "get_B_button",
                 "left_axis_click": "get_left_axis_click", "right_axis_click": "get_right_axis_click"}
        with self.lock:
            for key in self.config.buttons:
                getter = getattr(sdk, names[key], None)
                if getter is None:
                    continue
                self.getter_keys.add(key)
                try:
                    value = getter()
                    if not isinstance(value, Real) or value not in (0, 1):
                        raise ValueError(f"expected boolean or numeric 0/1, got {value!r}")
                    side, field = key.split("_", 1)
                    field = field + "_button" if field != "axis_click" else field
                    self._buttons(side, {field: value}, time.monotonic_ns(), False, origin="getter")
                    self.getter_errors.discard(key)
                except (ValueError, TypeError, RuntimeError) as exc:
                    if key not in self.getter_errors:
                        print(f"[pico-button] key={key} getter failed: {exc}", file=sys.stderr, flush=True)
                        self.getter_errors.add(key)

    def handle(self, snapshot, now=None):
        now = time.monotonic_ns() if now is None else now
        self.performance.sample("sdk_snapshot", now=now)
        with self.lock:
            if not isinstance(snapshot, Mapping):
                raise ValueError("SDK snapshot must be a mapping")
            controllers = snapshot.get("controllers", {})
            controllers = controllers if isinstance(controllers, Mapping) else {}
            # Decode commands before touching any body or analogue payload.
            for side in ("left", "right"):
                state = controllers.get(side, {})
                if isinstance(state, Mapping):
                    self._buttons(side, state, now, state.get("connected") is False)
            body = snapshot.get("body", {})
            body = body if isinstance(body, Mapping) else {}
            try:
                if not body.get("available", False):
                    raise ValueError("Body unavailable")
                rows = body["poses"]
                if len(rows) != 24:
                    raise ValueError("Body requires 24 poses")
                values = tuple(v for row in rows for v in canonical_pose(row))
                stamp = int(body.get("timestamp_ns", 0))
                if not stamp:
                    stamp = max((int(v) for v in body.get("imu_timestamps", ())), default=0)
                if stamp < 0:
                    raise ValueError("Negative body clock")
                self._emit("body", values, stamp, (stamp,) if stamp else values, now,
                           "body payload evidence" if not stamp else "")
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                self._invalid("body", now, str(exc))
            if self.config.hand_mode == "controller":
                for side in ("left", "right"):
                    state = controllers.get(side, {})
                    state = state if isinstance(state, Mapping) else {}
                    try:
                        values = (float(state["trigger"]), float(state["grip"]));
                        if not all(math.isfinite(v) and 0 <= v <= 1 for v in values):
                            raise ValueError("Invalid trigger/grip")
                        if state.get("connected") is False:
                            raise ValueError("Controller disconnected")
                        stamp = int(state.get("timestamp_ns", 0))
                        if stamp < 0:
                            raise ValueError("Negative controller clock")
                        pose = canonical_pose(state["pose"])
                        identity = (stamp,) if stamp else (values, pose, state.get("primary_button"),
                                                          state.get("secondary_button"), state.get("axis_click"))
                        self._emit(side, values, stamp, identity, now,
                                   "legacy SDK: payload evidence only" if not stamp else "")
                    except (ValueError, TypeError, KeyError, OverflowError) as exc:
                        self._invalid(side, now, str(exc))
            if self.config.hand_mode != "skeleton":
                return
            hands = snapshot.get("hands", {})
            hands = hands if isinstance(hands, Mapping) else {}
            for side in ("left", "right"):
                state = hands.get(side, {})
                try:
                    if not isinstance(state, Mapping) or not state.get("is_active", False):
                        raise ValueError("hand tracking inactive")
                    rows = state["tracking_state"]
                    if len(rows) != 26 or any(len(row) != 7 for row in rows):
                        raise ValueError("hand tracking requires 26 xyz+xyzw poses")
                    values = tuple(float(value) for row in rows for value in row)
                    if not all(math.isfinite(value) for value in values):
                        raise ValueError("hand tracking contains non-finite values")
                    stamp = int(state.get("timestamp_ns", 0))
                    if stamp < 0:
                        raise ValueError("Negative hand clock")
                    identity = (stamp,) if stamp else values
                    # SDK/OpenXR is palm-first; the canonical hand is wrist-first.
                    canonical = tuple(canonical_pose(rows[i]) for i in (1, 0, *range(2, 26)))
                    # Body canonical_pose returns wxyz; hand geometry consumes xyzw.
                    poses = tuple(p[:3] + p[4:] + p[3:4] for p in canonical)
                    points = canonical_hand_to_points(poses, side)
                    self._emit(side, tuple(float(v) for v in points.flat), stamp, identity, now)
                except (ValueError, TypeError, KeyError, OverflowError) as exc:
                    self._invalid(side, now, str(exc))

    def callback(self, snapshot):
        try:
            self.handle(snapshot)
        except BaseException as exc:
            self.error = exc


def poll_snapshot(sdk, *, include_hands=True):
    body = {"available": False}
    try:
        if sdk.is_body_data_available():
            clock = getattr(sdk, "get_body_timestamp_ns", lambda: 0)
            for _ in range(3):
                before = clock()
                poses = sdk.get_body_joints_pose()
                imu = getattr(sdk, "get_body_joints_timestamp", lambda: ())()
                after = clock()
                if before == after:
                    body = dict(available=True, poses=poses, timestamp_ns=after, imu_timestamps=imu)
                    break
    except (AttributeError, TypeError, ValueError, RuntimeError):
        pass
    controllers = {}
    for side, primary, secondary in (("left", "X", "Y"), ("right", "A", "B")):
        try:
            controllers[side] = {
                "pose": getattr(sdk, f"get_{side}_controller_pose")(),
                "trigger": getattr(sdk, f"get_{side}_trigger")(),
                "grip": getattr(sdk, f"get_{side}_grip")(),
                "primary_button": getattr(sdk, f"get_{primary}_button")(),
                "secondary_button": getattr(sdk, f"get_{secondary}_button")(),
                "axis_click": getattr(sdk, f"get_{side}_axis_click")(),
                "timestamp_ns": getattr(sdk, f"get_{side}_controller_timestamp_ns", lambda: 0)(),
            }
        except (AttributeError, TypeError, ValueError, RuntimeError):
            controllers[side] = {}
    if not include_hands:
        return {"body": body, "controllers": controllers}
    hands = {}
    for side in ("left", "right"):
        try:
            active = getattr(sdk, f"get_{side}_hand_is_active")()
            state = {"is_active": bool(active), "timestamp_ns": 0}
            if active:
                state["tracking_state"] = getattr(sdk, f"get_{side}_hand_tracking_state")()
                getter = getattr(sdk, f"get_{side}_hand_timestamp_ns", None)
                if getter is not None:
                    state["timestamp_ns"] = int(getter())
            hands[side] = state
        except (AttributeError, TypeError, ValueError, RuntimeError):
            hands[side] = {"is_active": False}
    return {"body": body, "controllers": controllers, "hands": hands}


def source_worker(config, inputs, events, stop, status, commands=None):
    sdk = None
    try:
        import xrobotoolkit_sdk as sdk
        adapter = PicoAdapter(inputs, events, stop, config)
        sdk.init()
        adapter.poll_buttons(sdk)
        if config.source_mode == "callback":
            if not hasattr(sdk, "register_frame_callback"):
                raise RuntimeError("Installed XRobot binding has no callback API; select polling")
            sdk.register_frame_callback(adapter.callback)
        status.put(("ready", "SDK connected; legacy controller freshness may use payload changes"))
        print(f"[pico] data={config.source_mode} button_loop_target_hz={max(config.control_hz, config.source_hz):g} "
              f"getter_keys={sorted(adapter.getter_keys)} callback_fallback={sorted(set(config.buttons)-adapter.getter_keys)}", flush=True)
        next_data = 0.0
        while not stop.is_set():
            adapter.performance.report()
            adapter.poll_buttons(sdk)
            if config.source_mode == "polling" and time.monotonic() >= next_data:
                adapter.handle(poll_snapshot(sdk, include_hands=config.hand_mode == "skeleton"))
                next_data = time.monotonic() + 1.0 / config.source_hz
            if adapter.error is not None:
                raise RuntimeError("PICO callback failed") from adapter.error
            stop.wait(1.0 / max(config.control_hz, config.source_hz))
        if adapter.error is not None:
            raise RuntimeError("PICO callback failed") from adapter.error
    except BaseException as exc:
        print(f"PICO source error: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        status.put(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        if sdk is not None:
            if hasattr(sdk, "clear_frame_callback"):
                sdk.clear_frame_callback()
            sdk.close()
