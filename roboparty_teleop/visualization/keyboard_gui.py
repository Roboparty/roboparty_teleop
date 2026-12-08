"""Optional viser controls that emit the same A/X edges as the PICO pads."""

from __future__ import annotations

from typing import Any


def attach_keyboard_gui(gui: Any, keyboard: Any) -> None:
    """Add Start (A) / Stop (X) buttons when the viewer GUI supports them."""

    if gui is None or keyboard is None:
        return
    reference_only = getattr(keyboard, "reference_only", False)
    add_markdown = getattr(gui, "add_markdown", None)
    if add_markdown is not None:
        add_markdown(
            ("**Reference output only:** `A` resume, `X` pause. "
             "Use PICO for robot control: `Y` reset, `A+B` start policy, "
             "`A` follow, `X` standby, `B` stop policy."
             if reference_only else
             "**Keyboard:** `A` start (right primary), `X` stop (left primary)")
        )
    add_button = getattr(gui, "add_button", None)
    if add_button is None:
        return
    start = add_button("Resume reference (A)" if reference_only else "Start (A)")
    stop = add_button("Pause reference (X)" if reference_only else "Stop (X)")
    on_start = getattr(start, "on_click", None)
    if on_start is not None:
        on_start(lambda _: keyboard.pulse_right_primary())
    on_stop = getattr(stop, "on_click", None)
    if on_stop is not None:
        on_stop(lambda _: keyboard.pulse_left_primary())
