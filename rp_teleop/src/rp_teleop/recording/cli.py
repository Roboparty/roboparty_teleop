"""Unified recording list, pull and replay commands; stdlib only."""

import argparse
from datetime import datetime
import importlib.util
from pathlib import Path
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[3]
# Load only the offline helper; importing rp_teleop also initializes runtime imports.
_spec = importlib.util.spec_from_file_location("recording_transfer", Path(__file__).with_name("transfer.py"))
transfer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(transfer)


def common_options(parser):
    parser.add_argument("--config", type=Path, default=argparse.SUPPRESS, help="Transfer configuration JSON")
    parser.add_argument("--local-root", type=Path, default=argparse.SUPPRESS, help="Local recordings directory")
    parser.add_argument("--host", default=argparse.SUPPRESS, help="Robot SSH host or alias")
    parser.add_argument("--port", type=int, default=argparse.SUPPRESS, help="Robot SSH port")
    parser.add_argument("--remote-root", default=argparse.SUPPRESS, help="Robot recordings directory")
    parser.add_argument("--batch-mode", action="store_true", default=argparse.SUPPRESS,
                        help="Disable SSH authentication prompts")


def make_parser():
    parser = argparse.ArgumentParser(prog="./record", description=__doc__,
                                     epilog="Without a command, open the interactive menu.")
    common_options(parser)
    parser.set_defaults(config=PROJECT / "configs/recording_transfer.json", local_root=None,
                        host=None, port=None, remote_root=None, batch_mode=False)
    commands = parser.add_subparsers(dest="command")
    listing = commands.add_parser("list", help="List local recordings; --remote lists robot recordings")
    common_options(listing)
    listing.add_argument("--remote", action="store_true")
    pull = commands.add_parser("pull", help="Download the latest saved recording, a session ID, or --all")
    common_options(pull)
    pull.add_argument("session", nargs="?", help="Recording directory name; default: latest saved")
    pull.add_argument("--all", action="store_true")
    pull.add_argument("--replay", action="store_true", help="Open the downloaded recording")
    pull.add_argument("--mode", choices=("local", "web"), default="local")
    replay = commands.add_parser("replay", help="Replay the latest local recording or a session ID")
    common_options(replay)
    replay.add_argument("session", nargs="?", help="Recording directory name; default: latest saved locally")
    replay.add_argument("--mode", choices=("local", "web"), default="local")
    replay.add_argument("--save-only", action="store_true", help="Build/verify cache without opening a window")
    replay.add_argument("--output", type=Path, help="Override the replay cache directory")
    replay.add_argument("--preview-width", type=int)
    replay.add_argument("--stale-ms", type=float)
    replay.add_argument("--hand-stale-ms", type=float)
    replay.add_argument("--web-port", type=int)
    replay.add_argument("--grpc-port", type=int)
    return parser


def root_for(args):
    config = transfer.load_config(args.config, require_remote=False)
    return transfer.local_root(config, PROJECT, args.local_root)


def transfer_arguments(args):
    result = ["--config", str(args.config)]
    for option in ("local_root", "host", "port", "remote_root"):
        value = getattr(args, option)
        if value is not None:
            result += ["--" + option.replace("_", "-"), str(value)]
    if args.batch_mode:
        result.append("--batch-mode")
    return result


def local_sessions(root):
    return sorted(transfer.list_recordings(root / "raw"),
                  key=lambda row: (row["start_time_ns"], row["name"]), reverse=True)


def local_listing(rows, root):
    print(f"Local recordings: {root / 'raw'}")
    if not rows:
        print("No local recordings. Download with: ./record pull")
        return
    transfer.print_listing(rows, root)


def dispatch(args):
    if args.command == "pull":
        if args.all and (args.session or args.replay):
            raise ValueError("--all cannot be combined with a session ID or --replay")
        options = transfer_arguments(args)
        options += ["--all"] if args.all else ["--session", transfer.session_name(args.session)] if args.session else ["--latest"]
        if args.replay:
            options += ["--replay", "--mode", args.mode]
        return transfer.main(options)
    if args.command == "list" and args.remote:
        return transfer.main([*transfer_arguments(args), "--list"])
    root = root_for(args)
    rows = local_sessions(root)
    if args.command == "list":
        local_listing(rows, root)
        return 0
    if args.command == "replay":
        if not rows:
            raise ValueError(f"No local recordings in {root / 'raw'}; run ./record pull first")
        name = transfer.select_sessions(rows, argparse.Namespace(session=args.session, latest=True))[0]
        session = root / "raw" / name
        output = args.output.expanduser() if args.output else root / "replay" / name
        command = [str(PROJECT / "scripts/replay_recording.sh"), str(session),
                   "--output", str(output), "--mode", args.mode]
        if args.save_only:
            command.append("--save-only")
        for option in ("preview_width", "stale_ms", "hand_stale_ms", "web_port", "grpc_port"):
            value = getattr(args, option)
            if value is not None:
                command += ["--" + option.replace("_", "-"), str(value)]
        print(f"Replay: {name}\nCache: {output}", flush=True)
        return subprocess.call(command)
    raise ValueError(f"Unknown command: {args.command}")


def menu(args, parser):
    while True:
        print("\n录制管理\n"
              "  1  查看本地录制\n"
              "  2  查看机器人录制\n"
              "  3  下载最新一段\n"
              "  4  下载最新一段并回放\n"
              "  5  回放本地最新一段\n"
              "  6  选择本地录制回放\n"
              "  7  下载全部已保存录制\n"
              "  0  退出")
        try:
            choice = input("选择: ").strip()
            if choice == "0":
                return 0
            commands = {"1": ["list"], "2": ["list", "--remote"], "3": ["pull"],
                        "4": ["pull", "--replay"], "5": ["replay"], "7": ["pull", "--all"]}
            if choice == "6":
                root = root_for(args)
                rows = [row for row in local_sessions(root) if row["status"] == "saved" and not row.get("error")]
                if not rows:
                    print("没有可回放的本地录制，请先下载。")
                    continue
                for index, row in enumerate(rows, 1):
                    stamp = datetime.fromtimestamp(row["start_time_ns"] / 1e9).strftime("%Y-%m-%d %H:%M:%S")
                    duration = f"{row['duration_s']:.1f}s" if row["duration_s"] is not None else "-"
                    print(f"  {index}  {row['name']}  {stamp}  {duration}")
                selection = input("录制序号（0 返回）: ").strip()
                if selection == "0":
                    continue
                if not selection.isdecimal() or not 1 <= int(selection) <= len(rows):
                    print("无效序号。")
                    continue
                command = ["replay", rows[int(selection) - 1]["name"]]
            elif choice in commands:
                command = commands[choice]
            else:
                print("请选择 0 到 7。")
                continue
            parsed = parser.parse_args([*transfer_arguments(args), *command])
            result = dispatch(parsed)
            if result:
                print(f"操作未完成，退出码: {result}", file=sys.stderr)
        except EOFError:
            return 0
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"操作失败: {exc}", file=sys.stderr)


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            if not sys.stdin.isatty():
                parser.print_help()
                return 0
            return menu(args, parser)
        return dispatch(args)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Record failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
