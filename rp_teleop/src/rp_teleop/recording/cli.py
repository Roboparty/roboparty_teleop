"""Interactive recording manager; stdlib only."""

import argparse
from datetime import datetime
import importlib.util
import json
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
                                     epilog="Run in a terminal to open the menu. No subcommands are supported.")
    common_options(parser)
    parser.set_defaults(config=PROJECT / "configs/recording_transfer.json", local_root=None,
                        host=None, port=None, remote_root=None, batch_mode=False)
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


def replay_selected(args, name):
    root = root_for(args)
    with transfer.transfer_lock(root):
        name = transfer.select_sessions(local_sessions(root), argparse.Namespace(session=name, latest=False))[0]
        session = root / "raw" / name
        output = root / "replay" / name
        command = [str(PROJECT / "scripts/replay_recording.sh"), str(session),
                   "--output", str(output), "--mode", "local"]
        print(f"Replay: {name}\nCache: {output}", flush=True)
        return subprocess.call(command)


def menu(args):
    while True:
        print("\n录制管理\n  1  机器人录制\n  2  本机录制\n  0  退出")
        try:
            choice = input("选择: ").strip()
            if choice == "0":
                return 0
            if choice in ("1", "2"):
                recording_menu(args, remote_mode=choice == "1")
            else:
                print("请选择 0、1 或 2。")
        except EOFError:
            return 0
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
            print(f"操作失败: {exc}", file=sys.stderr)


def select_rows(text, rows, *, single=False):
    text = text.strip().lower()
    if text == "0":
        return []
    indices = set()
    if text == "all":
        indices.update(range(1, len(rows) + 1))
    else:
        for token in text.split():
            bounds = token.split("-")
            if len(bounds) not in (1, 2) or not all(b.isdecimal() for b in bounds):
                raise ValueError("请输入序号，例如 1 3 5、2-6 或 all")
            first, last = int(bounds[0]), int(bounds[-1])
            if not 1 <= first <= last <= len(rows):
                raise ValueError("序号超出当前列表范围")
            indices.update(range(first, last + 1))
    if not indices or (single and len(indices) != 1):
        raise ValueError("此操作请选择一段录制" if single else "没有选中录制")
    return [rows[i - 1] for i in sorted(indices)]


def managed_local_rows(root):
    rows = {row["name"]: row for row in local_sessions(root)}
    for category in (".incoming", "replay", "transfers"):
        parent = transfer.checked_path(root, category)
        if not parent.exists():
            continue
        for path in parent.iterdir():
            name = path.stem if category == "transfers" and path.suffix == ".json" else path.name
            if category == "transfers" and path.suffix != ".json":
                continue
            if not transfer.SESSION_NAME.fullmatch(name):
                continue
            rows.setdefault(name, {"name": name, "status": "partial" if category == ".incoming" else "cache-only",
                                   "start_time_ns": 0, "duration_s": None, "bytes": None})
    return sorted(rows.values(), key=lambda r: (r["start_time_ns"], r["name"]), reverse=True)


def size_label(value):
    return "-" if value is None else f"{value / 1024**2:.1f} MiB"


def backup_label(root, row, remote):
    name = row["name"]
    target = transfer.checked_path(root, "raw", name)
    if not target.is_dir():
        return "下载未完成" if (root / ".incoming" / name).exists() else "未下载"
    try:
        report = json.loads(transfer.checked_path(root, "transfers", name + ".json").read_text())
        if (report.get("status") == "complete" and report.get("host") == remote.host
                and report.get("remote_root") == remote.root):
            return "下载时已校验"
    except (OSError, ValueError, TypeError):
        pass
    return "本机存在，未确认"


def show_rows(rows, root, remote=None):
    print("序号  录制编号  开始时间  时长  状态  原始大小  " + ("本机副本" if remote else "缓存大小"))
    for index, row in enumerate(rows, 1):
        stamp = datetime.fromtimestamp(row["start_time_ns"] / 1e9).strftime("%m-%d %H:%M:%S") if row["start_time_ns"] else "-"
        duration = f"{row['duration_s']:.1f}s" if row["duration_s"] is not None else "-"
        try:
            if remote:
                extra = backup_label(root, row, remote)
            else:
                cache = transfer.checked_path(root, "replay", transfer.session_name(row["name"]))
                extra = size_label(sum(p.stat().st_size for p in transfer.files_in(cache))) if cache.exists() else "无"
        except (OSError, ValueError):
            extra = "不可读取"
        print(f"{index:>4}  {row['name']}  {stamp}  {duration}  {row['status']}  {size_label(row['bytes'])}  {extra}")
    if not rows:
        print("暂无录制。")


def delete_selected(root, rows, *, remote=None, cache_only=False):
    # Hold the local transfer lock throughout confirmation and execution.
    with transfer.transfer_lock(root):
        plans = []
        for row in rows:
            name = transfer.session_name(row["name"])
            plan = remote.query("delete-plan", name) if remote else transfer.deletion_plan(root, name, cache_only=cache_only)
            plans.append(plan)
        location = f"机器人 {remote.host}:{remote.root}" if remote else f"本机 {root}"
        print(f"\n即将永久删除：{location}" + (" 的回放缓存" if cache_only else " 的录制数据"))
        total = 0
        for row, plan in zip(rows, plans):
            amount = sum(entry["bytes"] for entry in plan["entries"])
            total += amount
            print(f"  {plan['name']}  {size_label(amount)}")
            for entry in plan["entries"]:
                print(f"    {Path(remote.root) / entry['path'] if remote else root / entry['path']}")
            if remote:
                print(f"    本机副本：{backup_label(root, row, remote)}；本次未重新校验副本")
        print(f"共 {len(plans)} 段，预计释放 {size_label(total)}；另一端数据保留。")
        if input("确认删除？[y/N]: ").strip().lower() != "y":
            print("已取消，未删除数据。")
            return
        failures = []
        for plan in plans:
            try:
                if remote:
                    remote.query("delete", json.dumps(plan))
                else:
                    transfer.delete_recording(root, plan)
                print(f"已删除：{plan['name']}")
            except (OSError, ValueError, TypeError, subprocess.CalledProcessError) as exc:
                failures.append(plan["name"])
                print(f"删除失败：{plan['name']}: {exc}")
        if failures:
            print("失败项（可能有部分文件已删除，请刷新检查）：" + ", ".join(failures))


def recording_menu(args, *, remote_mode):
    root = root_for(args)
    remote = None
    if remote_mode:
        config = transfer.load_config(args.config, {key: getattr(args, key) for key in ("host", "port", "remote_root")})
        remote = transfer.Remote(config, args.batch_mode)
    while True:
        print(f"\n{'机器人 ' + remote.host + ':' + remote.root if remote else '本机 ' + str(root)}", flush=True)
        rows = sorted(remote.query("list"), key=lambda r: (r["start_time_ns"], r["name"]), reverse=True) if remote else managed_local_rows(root)
        show_rows(rows, root, remote)
        print("\n  1  下载\n  2  下载并回放\n  3  删除机器人录制" if remote else
              "\n  1  回放\n  2  删除本机录制及缓存\n  3  仅清理回放缓存")
        print("  r  刷新\n  0  返回")
        try:
            choice = input("选择功能: ").strip().lower()
            if choice == "0":
                return
            if choice == "r":
                continue
            if choice not in ("1", "2", "3"):
                print("无效功能。")
                continue
            if not rows:
                continue
            single = choice == "2" if remote else choice == "1"
            selected = select_rows(input("录制序号（单段）: " if single else "录制序号（如 1 3、2-6、all；0 返回）: "), rows, single=single)
            if not selected:
                continue
            deleting = choice == "3" if remote else choice in ("2", "3")
            if deleting:
                delete_selected(root, selected, remote=remote, cache_only=not remote and choice == "3")
                continue
            failures = []
            for row in selected:
                name = row["name"]
                if row["status"] != "saved" or row.get("error"):
                    print(f"跳过 {name}：不是可用的 saved 录制。")
                    failures.append(name)
                    continue
                try:
                    if remote:
                        options = [*transfer_arguments(args), "--session", transfer.session_name(name)]
                        if choice == "2":
                            options += ["--replay", "--mode", "local"]
                        result = transfer.main(options)
                    else:
                        result = replay_selected(args, name)
                except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                    print(f"失败 {name}: {exc}")
                    result = 1
                if result:
                    failures.append(name)
                else:
                    print(f"完成：{name}")
            if failures:
                print("未完成：" + ", ".join(failures))
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
            print(f"操作失败: {exc}")


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        if not sys.stdin.isatty():
            parser.print_help()
            return 0
        return menu(args)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Record failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
