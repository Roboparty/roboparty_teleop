"""Legacy RPHand controller mapping, separate from display-only presets."""

from ..contracts.targets import HandTarget


def controller_target(values, config):
    trigger, grip = values
    deadzone, scale = config["deadzone"], config["scale"]
    trigger = max(0.0, min(1.0, trigger))
    grip = max(0.0, min(1.0, grip))
    trigger = trigger * scale if trigger >= deadzone else 0.0
    grip = grip * scale if grip >= deadzone else 0.0
    return HandTarget(tuple(round(10000 * max(o + trigger * (g-o), o + grip * (p-o)))
                            for o, g, p in zip(config["open"], config["grasp"], config["pinch"])))
