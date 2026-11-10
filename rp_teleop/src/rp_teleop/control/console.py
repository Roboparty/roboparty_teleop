"""Terminal control reference shared with keyboard decoding."""

import os
import sys

from .gamepad import BUTTON_LABELS


KEYBOARD_ACTIONS = {
    "A": "A", "X": "X", "B": "RECORD_START", "S": "RECORD_STOP", "E": "E",
    "N": "N", "F": "F", "C": "C", "R": "R", "H": "HELP",
}
ACTION_LABELS = {
    "A": "Follow / resume body and both hands",
    "X": "Restore standing pose and open hands",
    "RECORD_START": "Start robot recording",
    "RECORD_STOP": "Stop recording and save on robot",
    "E": "Toggle target publishing",
    "N": "Start / resume PN capture (auto-starts at launch)",
    "F": "Stop PN capture",
    "C": "PN calibration: stand mode, then 10-second preparation",
    "R": "Restore original PN hand posture",
    "HELP": "Show this control reference",
    "STOP": "Exit teleop; robot recording is not stopped automatically",
}
PICO_KEYS = {"right_primary": "Right A", "left_primary": "Left X",
             "right_secondary": "Right B", "left_secondary": "Left Y",
             "right_axis_click": "Right stick", "left_axis_click": "Left stick"}


def colored(text, color, *, stream=None):
    stream = sys.stdout if stream is None else stream
    if not os.environ.get("NO_COLOR") and stream.isatty():
        return f"\033[{color}m{text}\033[0m"
    return text


def control_reference(config, *, color=False):
    recording = config.ros_enabled and config.recording["enabled"]

    def paint(text, code):
        return f"\033[{code}m{text}\033[0m" if color else text

    def label(action):
        if action == "C":
            delay = config.pn.get("calibration_delay_s", 10)
            return f"PN calibration: stand mode, then {delay:g}-second preparation"
        if action in ("RECORD_START", "RECORD_STOP") and not recording:
            return ACTION_LABELS[action] + " [disabled; --recording required]"
        return ACTION_LABELS[action]

    lines = [paint("=" * 66, "1;36"), paint("  RP TELEOP | SESSION CONTROLS", "1;36")]
    lines.append("  TARGET PUBLISH: " + paint("E toggles on/off", "1;33"))
    lines.append(f"  ROS: {'ON' if config.ros_enabled else 'OFF'} | "
                 f"RECORDING: {'ON' if recording else 'OFF (--recording required)'} | "
                 f"DJ06: {'ON' if config.dj06['enabled'] else 'OFF'} | "
                 f"GAMEPAD: {'ON' if config.gamepad['enabled'] else 'OFF'}")
    lines.append(paint("  KEYBOARD", "1;33"))
    for key, action in (*KEYBOARD_ACTIONS.items(), ("Esc/Ctrl+C", "STOP")):
        suffix = " [PN only; unavailable]" if action in ("N", "F", "C", "R") and config.source_kind == "pico" else ""
        lines.append(f"    {paint(key.ljust(12), '1;32')} {label(action)}{suffix}")
    if config.source_kind == "pico" and config.buttons:
        lines.append(paint("  PICO CONTROLLERS", "1;35"))
        for key, action in config.buttons.items():
            lines.append(f"    {paint(PICO_KEYS[key].ljust(12), '1;32')} {label(action)}")
    if config.dj06["enabled"]:
        lines.append(paint(f"  DJ06 | {config.dj06['address']}", "1;35"))
        for key, action in config.dj06["buttons"].items():
            name = {114: "Button A", 116: "Button B"}.get(key, f"Key {key}")
            lines.append(f"    {paint(name.ljust(12), '1;32')} {label(action)}")
        for direction in ("UP", "DOWN", "LEFT", "RIGHT"):
            action = config.dj06["mapping"].get(direction)
            detail = label(action) if action else "Unassigned"
            if action == "C" and config.source_kind == "pico":
                detail += " [unavailable for PICO]"
            lines.append(f"    {paint(('Swipe ' + direction).ljust(12), '1;32')} {detail}")
        lines.append("    Tap          Unassigned")
    if config.gamepad["enabled"]:
        lines.append(paint(f"  GAMEPAD | {config.gamepad['address']}", "1;35"))
        for code, action in config.gamepad["buttons"].items():
            name = BUTTON_LABELS.get(code, f"Key {code}")
            detail = label(action)
            if action == "C" and config.source_kind == "pico":
                detail += " [unavailable for PICO]"
            lines.append(f"    {paint(name.ljust(12), '1;32')} {detail}")
    lines.append(paint("=" * 66, "1;36"))
    return "\n".join(lines)


def print_controls(config):
    print(control_reference(config, color=sys.stdout.isatty() and not os.environ.get("NO_COLOR")), flush=True)
