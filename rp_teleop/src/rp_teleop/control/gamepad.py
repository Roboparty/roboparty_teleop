"""Linux evdev gamepad buttons feeding the shared teleoperation controls."""

import contextlib
import fcntl
import queue
from pathlib import Path
import selectors
import struct
import time

from evdev import InputDevice, ecodes

from ..contracts.frames import ControlEvent

BUTTON_LABELS = {172: "Home", 304: "A", 305: "B", 307: "X", 308: "Y", 310: "LB", 311: "RB",
                 314: "View", 315: "Menu", 316: "Home", 317: "LS", 318: "RS",
                 ecodes.BTN_DPAD_DOWN: "D-pad Down"}


def gamepad_settings(document, allowed_actions):
    if not isinstance(document, dict) or set(document) - {"enabled", "name", "buttons"}:
        raise ValueError("gamepad must contain only enabled, name and buttons")
    result = {"enabled": document.get("enabled", False),
              "name": document.get("name", ""), "buttons": document.get("buttons", {})}
    if not isinstance(result["enabled"], bool) or not isinstance(result["name"], str):
        raise ValueError("gamepad.enabled and gamepad.name are invalid")
    if (not isinstance(result["buttons"], dict)
            or any(type(code) is not int or not 0 < code <= 0x2ff for code in result["buttons"])
            or any(not isinstance(action, str) or action not in allowed_actions
                   for action in result["buttons"].values())):
        raise ValueError("Invalid gamepad buttons")
    if result["enabled"] and not result["name"].strip():
        raise ValueError("gamepad.name is required when enabled")
    return result


def find_devices(name):
    paths = []
    for entry in sorted(Path("/sys/class/input").glob("event*")):
        try:
            device_name = (entry / "device/name").read_text().strip()
        except OSError:
            continue
        if device_name == name:
            paths.append(Path("/dev/input") / entry.name)
    return paths


class ButtonDecoder:
    def __init__(self, held=()):
        self.held = set(held)

    def feed(self, kind, code, value):
        # Normalize the Xbox vertical hat axis to the Linux D-pad button code.
        if kind == ecodes.EV_ABS and code == ecodes.ABS_HAT0Y:
            kind, code, value = ecodes.EV_KEY, ecodes.BTN_DPAD_DOWN, int(value == 1)
        if kind != ecodes.EV_KEY:
            return None
        if value == 0:
            self.held.discard(code)
        elif value == 1 and code not in self.held:
            self.held.add(code)
            return code
        return None


def gamepad_worker(config, events, stop, *, grab=True, report_unmapped=False):
    name = config.get("name", "").strip()
    if not name:
        print("[gamepad] disabled: no name configured", flush=True)
        return
    sequence = 0
    last_notice = None

    def notice(message):
        nonlocal last_notice
        if message != last_notice:
            print(f"[gamepad] {message}", flush=True)
            last_notice = message

    while not stop.is_set():
        paths = find_devices(name)
        if not paths:
            notice(f"waiting for device: {name}; keyboard remains available")
        if len(paths) > 1:
            notice(f"multiple devices named {name!r}; connect only one; keyboard remains available")
            stop.wait(1.0)
            continue
        for path in paths:
            if stop.is_set():
                break
            device = None
            grabbed = False
            try:
                device = InputDevice(str(path))
                capabilities = device.capabilities()
                supported = set(capabilities.get(ecodes.EV_KEY, []))
                if ecodes.BTN_SOUTH not in supported:
                    continue
                held = set(device.active_keys())
                for code, info in capabilities.get(ecodes.EV_ABS, []):
                    if code == ecodes.ABS_HAT0Y:
                        supported.add(ecodes.BTN_DPAD_DOWN)
                        if info.value == 1:
                            held.add(ecodes.BTN_DPAD_DOWN)
                missing = set(config["buttons"]) - supported
                if missing:
                    raise OSError(f"configured button codes unavailable: {sorted(missing)}")
                if grab:
                    device.grab()
                    grabbed = True
                # python-evdev exposes reads/state but no EVIOCSCLOCKID wrapper.
                fcntl.ioctl(device.fd, 0x400445A0, struct.pack("i", time.CLOCK_MONOTONIC))
                decoder = ButtonDecoder(held)
                # Discard queued events predating the initial held-button snapshot.
                ready_ns = time.monotonic_ns()
                notice(f"connected name={name} device={path} exclusive={grab}")
                print(f"[gamepad] buttons={config['buttons']}", flush=True)
                with selectors.DefaultSelector() as selector:
                    selector.register(device.fd, selectors.EVENT_READ)
                    while not stop.is_set():
                        if not selector.select(0.1):
                            continue
                        try:
                            packets = list(device.read())
                        except BlockingIOError:
                            continue
                        if not packets:
                            raise OSError("device disconnected")
                        for packet in packets:
                            if stop.is_set():
                                break
                            if packet.type == ecodes.EV_SYN and packet.code == ecodes.SYN_DROPPED:
                                raise OSError("input events dropped; reopening to resynchronize")
                            if packet.sec * 1_000_000_000 + packet.usec * 1000 <= ready_ns:
                                continue
                            button = decoder.feed(packet.type, packet.code, packet.value)
                            if button is None:
                                continue
                            action = config["buttons"].get(button)
                            if action is None and not report_unmapped:
                                continue
                            print(f"[control-received] source=gamepad "
                                  f"button={BUTTON_LABELS.get(button, button)} code={button} "
                                  f"action={action or 'unassigned'}", flush=True)
                            if action is not None:
                                sequence += 1
                                event = ControlEvent(action, "gamepad", sequence, time.monotonic_ns())
                                try:
                                    events.put_nowait(event)
                                except queue.Full:
                                    notice("control queue overflow; stopping")
                                    stop.set()
                                    return
            except OSError as exc:
                notice(f"{path}: {exc}; retrying; keyboard remains available")
            finally:
                if device is not None:
                    if grabbed:
                        with contextlib.suppress(OSError):
                            device.ungrab()
                    device.close()
        stop.wait(1.0)
