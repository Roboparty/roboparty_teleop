"""Run one hand node, or supervise two independent hand processes."""

import argparse
from pathlib import Path
import sys

from .config import DEFAULT_CONFIG, load_parameters


def worker_commands(*, python=sys.executable, config=DEFAULT_CONFIG, sides=("left", "right"), mode=None, grasp_scale=None):
    commands = {}
    for side in sides:
        command = [str(python), "-m", "dexhand", "--side", side, "--config", str(Path(config).resolve())]
        if mode is not None:
            command.extend(["--mode", mode])
        if grasp_scale is not None:
            command.extend(["--grasp-scale", str(grasp_scale)])
        commands[f"dexhand_{side}"] = command
    return commands


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", choices=("left", "right", "both"), default="both")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--mode", "--hand-mode", choices=("controller", "skeleton"), default=None,
                        help="override YAML mode (bundled default: controller)")
    parser.add_argument("--grasp-scale", type=float, default=None)
    arguments = list(sys.argv[1:] if argv is None else argv)
    ros_args = []
    if "--ros-args" in arguments:
        index = arguments.index("--ros-args")
        ros_args, arguments = arguments[index:], arguments[:index]
    args = parser.parse_args(arguments)
    if sys.version_info[:2] != (3, 10):
        parser.error("DexHand requires Python 3.10")
    sides = ("left", "right") if args.side == "both" else (args.side,)
    parameters = {side: load_parameters(args.config, side=side, mode=args.mode, grasp_scale=args.grasp_scale) for side in sides}
    if args.side == "both":
        from .processes import run_processes

        commands = worker_commands(config=args.config, mode=args.mode, grasp_scale=args.grasp_scale)
        for command in commands.values():
            command.extend(ros_args)
        return run_processes(commands)
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.parameter import Parameter
    from .bridge import DexHandTeleopBridge

    rclpy.init(args=ros_args)
    node = None
    try:
        node = DexHandTeleopBridge(
            node_name=f"dexhand_teleop_{args.side}",
            parameter_overrides=[Parameter(key, value=value) for key, value in parameters[args.side].items()],
        )
        if parameters[args.side].get("enable_skeleton", True) and node.retargeter is None:
            raise RuntimeError("skeleton initialization failed")
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
