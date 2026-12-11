"""Configuration and dependency checks for roboparty_teleop."""

from __future__ import annotations

import argparse
import faulthandler
import importlib
import json
from pathlib import Path
import signal
import sys

from .config import body_processor_names, load_config, resolve_retargeter


def main() -> int:
    faulthandler.enable()
    if hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    parser = argparse.ArgumentParser(description="RoboParty Teleop configuration checker and runner")
    parser.add_argument("--config", default="roboparty_teleop/default.yaml")
    parser.add_argument("--check-sdk", action="store_true")
    parser.add_argument("--run", action="store_true", help="run live teleoperation until interrupted")
    parser.add_argument("--sparse5", action="store_true", help="publish 28-DoF RP1 references and sparse5 poses")
    parser.add_argument("--sparse5-view", action="store_true", help="show the five RP1 reference positions in a browser")
    parser.add_argument(
        "--show-effective",
        action="store_true",
        help="print the fully resolved effective configuration as YAML and exit",
    )
    parser.add_argument(
        "--describe",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="describe configuration schema options (e.g. --describe input.capture)",
    )
    args = parser.parse_args()
    if args.describe is not None:
        from .config_schema import describe_schema_path

        try:
            print(describe_schema_path(args.describe or None))
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0
    if args.sparse5_view and not args.sparse5:
        parser.error("--sparse5-view requires --sparse5")
    config = load_config(args.config, sparse5=args.sparse5, sparse5_view=args.sparse5_view)
    if args.show_effective:
        import yaml

        from .config import config_to_effective_dict

        print(
            yaml.safe_dump(
                config_to_effective_dict(config),
                sort_keys=False,
                allow_unicode=True,
            ),
            end="",
        )
        if not args.run:
            return 0
    result = {
        "config": args.config,
        "source": config.source,
        "source_mode": config.source_mode,
        "components": list(config.components),
        "input_fields": config.acquisition_plan.as_dict(),
        "processors": list(config.processors),
        "retarget": config.retarget,
        "outputs": list(config.outputs),
        "supervision": dict(config.supervision),
        "visualization": dict(config.visualization),
        "recording": dict(config.recording),
    }
    if args.check_sdk:
        try:
            sdk = importlib.import_module("xrobotoolkit_sdk")
            result["xrobotoolkit_sdk"] = getattr(sdk, "__file__", "unknown")
            result["native_callback"] = all(hasattr(sdk, name) for name in ("register_frame_callback", "clear_frame_callback", "has_frame_callback"))
        except ImportError as exc:
            result["xrobotoolkit_sdk_error"] = str(exc)
        names = body_processor_names(config.processors)
        if config.retarget and names:
            options = dict(config.processor_options.get(names[0]) or {})
            if resolve_retargeter(names[0], options) == "gmr":
                try:
                    from .integrations import import_gmr_solver

                    solver, _, _ = import_gmr_solver()
                    result["general_motion_retargeting"] = getattr(solver, "__module__", "unknown")
                except Exception as exc:
                    result["general_motion_retargeting_error"] = str(exc)
                for key in ("robot_xml", "ik_config"):
                    path = Path(str(options.get(key) or ""))
                    result[key] = str(path)
                    result[f"{key}_exists"] = path.is_file()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.run:
        from .runner import UnifiedTeleopRunner

        # Use the same cleanup path as Ctrl-C for process and terminal shutdown.
        for name in ("SIGTERM", "SIGHUP"):
            signum = getattr(signal, name, None)
            if signum is not None:
                signal.signal(signum, signal.default_int_handler)
        UnifiedTeleopRunner(config).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
