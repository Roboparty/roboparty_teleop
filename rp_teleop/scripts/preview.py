"""Development-only pose inspection. Does not connect to devices or publish commands."""

import argparse
from dataclasses import replace
import math
from pathlib import Path
import signal
import threading
import time

ROOT = Path(__file__).resolve().parents[1]

from rp_teleop import TeleopSession
from rp_teleop.config import PreviewConfig
from rp_teleop.contracts.targets import BodyTarget, HandTarget, TargetSnapshot


class PoseInspector:
    """Fixture producer outside the observer and production runtime."""

    def __init__(self, session: TeleopSession):
        self.session = session
        self.lock = threading.RLock()
        self.joints = {}
        self.hands = {}
        gui, config = session.server.gui, session.config
        self.animate = gui.add_checkbox("Animate", initial_value=False)
        reset = gui.add_button("Reset pose")
        with gui.add_folder("Hand poses", expand_by_default=True):
            presets = gui.add_button_group("Both hands", options=tuple(config.hand_presets))

        @presets.on_click
        def _preset(_):
            with self.lock:
                self.animate.value = False
                values = config.hand_presets[presets.value].counts
                for sliders in self.hands.values():
                    for slider, value in zip(sliders, values):
                        slider.value = value

        labels = ("Thumb spread", "Thumb flex", "Index", "Middle", "Ring", "Little")
        for side in ("left", "right"):
            with gui.add_folder(f"{side.title()} hand", expand_by_default=False):
                self.hands[side] = [
                    gui.add_slider(label, min=config.counts_range[0], max=config.counts_range[1],
                                   step=1, initial_value=value)
                    for label, value in zip(labels, config.hand_presets["open"].counts)
                ]
        limits = session.observer.backend.model.body_limits
        with gui.add_folder("Body joints (rad)", expand_by_default=False):
            for name, value in zip(config.stand.joint_names, config.stand.positions):
                low, high = limits[name]
                self.joints[name] = gui.add_slider(name.removesuffix("_joint"), min=low, max=high,
                                                  step=0.001, initial_value=value)
        with gui.add_folder("Root pose", expand_by_default=False):
            self.height = gui.add_slider("Height (m)", min=0.0, max=2.0, step=0.001,
                                         initial_value=config.stand.root_position[2])
            self.yaw = gui.add_slider("Yaw (rad)", min=-math.pi, max=math.pi, step=0.001, initial_value=0.0)

        @reset.on_click
        def _reset(_):
            with self.lock:
                self.animate.value = False
                for name, value in zip(config.stand.joint_names, config.stand.positions):
                    self.joints[name].value = value
                for sliders in self.hands.values():
                    for slider, value in zip(sliders, config.hand_presets["open"].counts):
                        slider.value = value
                self.height.value = config.stand.root_position[2]
                self.yaw.value = 0.0

    def target(self, sequence: int) -> TargetSnapshot:
        from viser.transforms import SO3
        config = self.session.config
        with self.lock:
            angles = {name: slider.value for name, slider in self.joints.items()}
            hands = {side: tuple(s.value for s in sliders) for side, sliders in self.hands.items()}
            if self.animate.value:
                phase = time.monotonic()
                for side, sign in (("left", 1), ("right", -1)):
                    name = f"{side}_shoulder_pitch_joint"
                    low, high = self.session.observer.backend.model.body_limits[name]
                    angles[name] = max(low, min(high, angles[name] + sign * 0.35 * math.sin(phase)))
                    fraction = (1 + math.sin(phase * 1.5 + (0 if side == "left" else math.pi))) / 2
                    hands[side] = tuple(a + fraction * (b - a) for a, b in zip(
                        config.hand_presets["open"].counts, config.hand_presets["grasp"].counts))
            root = (*config.stand.root_position[:2], self.height.value)
            quat = (SO3.from_z_radians(self.yaw.value) @ SO3(config.stand.root_wxyz)).wxyz
        return TargetSnapshot(
            BodyTarget(tuple(angles), tuple(angles.values()), root, quat),
            HandTarget(hands["left"]), HandTarget(hands["right"]), sequence, time.monotonic_ns(),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/teleop/preview.yaml")
    parser.add_argument("--port", type=int)
    parser.add_argument("--host")
    args = parser.parse_args()
    config = PreviewConfig.load(args.config)
    if args.host is not None:
        config = replace(config, host=args.host)
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error("--port must be in [1, 65535]")
        config = replace(config, port=args.port)
    stop = threading.Event()
    previous = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with TeleopSession(config) as session:
            inspector = PoseInspector(session)
            print(f"Pose inspector: http://{config.host}:{session.server.get_port()}", flush=True)
            sequence, last = 0, None
            while not stop.wait(1 / config.render_hz):
                session.observer.raise_if_failed()
                snapshot = inspector.target(sequence + 1)
                values = (snapshot.body, snapshot.left_hand, snapshot.right_hand)
                if values != last:
                    session.submit(snapshot)
                    sequence, last = snapshot.sequence, values
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
