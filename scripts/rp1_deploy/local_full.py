#!/usr/bin/env python3
"""Compose standalone body, hand and capture-client launch settings."""

import argparse
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile

import yaml

from dexhand.__main__ import worker_commands
from dexhand.config import load_parameters
from dexhand.processes import run_processes


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "configs/rp1_deploy/local_full.yaml"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="launcher YAML")
    parser.add_argument("--body-config", type=Path, default=None, help="override body pipeline YAML")
    parser.add_argument("--hands", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--capture", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--capture-setup", type=Path, default=None, help="workstation capture interface setup.bash")
    parser.add_argument("--hand-mode", choices=("controller", "skeleton"), default=None)
    parser.add_argument("--hand-config", type=Path, default=None)
    parser.add_argument("--grasp-scale", type=float, default=None)
    parser.add_argument("--dry-run", action="store_true", help="show settings without starting ROS nodes or SDK")
    return parser


def load_settings(args):
    path = args.config.expanduser().resolve()
    with path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    if not isinstance(settings, dict) or set(settings) - {"body_config", "hands", "capture"}:
        raise ValueError("launcher YAML accepts body_config, hands, capture")
    hands = dict(settings.get("hands", {}))
    capture = dict(settings.get("capture", {}))
    if set(hands) - {"enabled", "mode", "config", "grasp_scale"} or set(capture) - {"enabled", "setup"}:
        raise ValueError("unsupported hand or capture launcher setting")
    for values in (hands, capture):
        if not isinstance(values.get("enabled", True), bool):
            raise ValueError("enabled must be true or false")
    body_override = args.body_config or os.environ.get("RP1_DEPLOY_CONFIG")
    body = Path(body_override).expanduser().resolve() if body_override else (path.parent / settings["body_config"]).resolve()
    hand_config = args.hand_config.expanduser().resolve() if args.hand_config else (path.parent / hands.get("config", "../../dexhand/configs/teleop.yaml")).resolve()
    mode = args.hand_mode or hands.get("mode", "controller")
    if mode not in {"controller", "skeleton"}:
        raise ValueError("hands.mode must be controller or skeleton")
    capture_setup = args.capture_setup or os.environ.get("CAPTURE_SETUP")
    if capture_setup:
        capture_setup = Path(capture_setup).expanduser().resolve()
    elif capture.get("setup"):
        capture_setup = (path.parent / Path(capture["setup"]).expanduser()).resolve()
    return dict(
        body_config=body, hand_config=hand_config, mode=mode,
        capture_setup=capture_setup,
        hands=hands.get("enabled", True) if args.hands is None else args.hands,
        capture=capture.get("enabled", True) if args.capture is None else args.capture,
        grasp_scale=hands.get("grasp_scale") if args.grasp_scale is None else args.grasp_scale,
    )


def deployment_config(document, *, hands, capture):
    values = deepcopy(document)
    values.setdefault("recording", {})["enabled"] = capture
    if hands:
        inputs = values.setdefault("input", {})
        components = list(inputs.get("components", ()))
        for component in ("hands", "controllers"):
            if component not in components:
                components.append(component)
        inputs["components"] = components
        inputs["hands"] = {"pose": True, "active": True}
        inputs["controllers"] = dict.fromkeys(
            ("pose", "trigger", "grip", "axis", "axis_click", "primary", "secondary"), True,
        )
        values.setdefault("pico_topics", {}).update(enabled=True, required=True, independent=True)
    return values


def main(argv=None):
    args = build_parser().parse_args(argv)
    settings = load_settings(args)
    with settings["body_config"].open(encoding="utf-8") as stream:
        document = deployment_config(yaml.safe_load(stream), hands=settings["hands"], capture=settings["capture"])
    commands = {}
    if settings["hands"]:
        for side in ("left", "right"):
            load_parameters(settings["hand_config"], side=side, mode=settings["mode"], grasp_scale=settings["grasp_scale"])
        commands = worker_commands(
            config=settings["hand_config"], mode=settings["mode"], grasp_scale=settings["grasp_scale"],
        )
    print(f"Body: {settings['body_config']}", flush=True)
    print(f"Hands: {settings['hands']}, mode: {settings['mode']}, capture client: {settings['capture']}", flush=True)
    print(f"Hand Python: {sys.executable}", flush=True)
    if settings["capture"]:
        print(f"Capture setup: {settings['capture_setup'] or 'auto (repository install, then complete current environment)'}", flush=True)
    if args.dry_run:
        print(yaml.safe_dump(document, sort_keys=False))
        for name, command in commands.items():
            print(name, command)
        return 0
    environment = dict(os.environ)
    environment.setdefault("XR_SOURCE_MODE", "polling")
    if settings["capture"] and settings["capture_setup"]:
        environment["CAPTURE_SETUP"] = str(settings["capture_setup"])
    with tempfile.TemporaryDirectory(prefix="rp1-local-") as temporary:
        config = Path(temporary) / "teleop.yaml"
        config.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
        environment["RP1_DEPLOY_CONFIG"] = str(config)
        body_command = ["bash", str(PROJECT_ROOT / "scripts/rp1_deploy/run_local_recording.sh")]
        return run_processes({"body": body_command, **commands}, critical={"body"}, env=environment)


if __name__ == "__main__":
    raise SystemExit(main())
