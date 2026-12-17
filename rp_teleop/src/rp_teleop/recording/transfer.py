"""Pull finalized robot recordings using SSH/rsync, without ROS dependencies."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys


SESSION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")


def session_name(value):
    if not SESSION_NAME.fullmatch(value):
        raise ValueError(f"Invalid session directory name: {value!r}")
    return value


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def files_in(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"Expected a real directory: {directory}")
    files = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Unsupported symlink or special file: {path}")
        if path.is_file():
            files.append(path)
    return files


def snapshot(directory):
    files = {}
    for path in files_in(directory):
        before = path.stat()
        checksum = digest(path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(f"File changed while hashing: {path}")
        files[path.relative_to(directory).as_posix()] = {"bytes": after.st_size, "sha256": checksum}
    if "session.json" not in files or "bag/metadata.yaml" not in files or not any(
        name.startswith("bag/") and name.endswith(".mcap") for name in files
    ):
        raise ValueError(f"Missing session.json, bag/metadata.yaml or bag/*.mcap: {directory}")
    metadata = json.loads((directory / "session.json").read_text())
    if metadata.get("status") != "saved":
        raise ValueError(f"Session is not saved: {directory.name}: {metadata.get('status')}")
    return {"files": files, "metadata": metadata}


def remote_operation(operation, root, name=None):
    root = Path(root)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError(f"Remote recording root must be an existing absolute directory: {root}")
    if operation == "delete-plan":
        with transfer_lock(root):
            return deletion_plan(root, name, remote=True)
    if operation == "delete":
        expected = json.loads(name)
        with transfer_lock(root):
            return delete_recording(root, expected, remote=True)
    if operation == "snapshot":
        with transfer_lock(root):
            return snapshot(root / session_name(name))
    return list_recordings(root)


def list_recordings(root):
    root = Path(root)
    if not root.exists():
        return []
    rows = []
    for directory in sorted(root.iterdir()):
        if directory.name.startswith(".") or not directory.is_dir():
            continue
        row = {"name": directory.name, "status": "unreadable", "start_time_ns": 0,
               "duration_s": None, "bytes": None}
        try:
            session_name(directory.name)
            files = files_in(directory)
            metadata = json.loads((directory / "session.json").read_text())
            if not isinstance(metadata, dict):
                raise ValueError("session.json must contain an object")
            start = int(metadata.get("start_time_ns", 0))
            end = metadata.get("closed_time_ns")
            row.update(status=metadata.get("status", "unknown"), start_time_ns=start,
                       duration_s=(int(end) - start) / 1e9 if start and end else None,
                       bytes=sum(path.stat().st_size for path in files))
            # Read-only extras for the web data page; they do not affect status, sorting or locks.
            row.update(schema_version=metadata.get("schema_version"), task=metadata.get("task"),
                       ego_enabled=metadata.get("ego_enabled"), closed_time_ns=end,
                       recorder_error=metadata.get("error"),
                       missing_topics=metadata.get("missing_topics") or [],
                       queue_dropped=metadata.get("queue_dropped"))
        except (OSError, ValueError, TypeError) as exc:
            row["error"] = str(exc)
        rows.append(row)
    return rows


class Remote:
    def __init__(self, config, batch_mode=False):
        self.host = config["host"]
        self.root = config["remote_root"]
        self.ssh = ["ssh", "-p", str(config["port"]), "-o",
                    f"ConnectTimeout={config['connect_timeout']}", "-o", "ServerAliveInterval=15",
                    "-o", "ServerAliveCountMax=3"]
        if batch_mode:
            self.ssh += ["-o", "BatchMode=yes"]

    def query(self, operation, name=None):
        # Send the stdlib-only helper over stdin; install nothing on the robot.
        command = shlex.join(["python3", "-", "--remote", operation, self.root, *([name] if name else [])])
        result = subprocess.run([*self.ssh, self.host, command], input=Path(__file__).read_text(),
                                text=True, stdout=subprocess.PIPE, check=True)
        return json.loads(result.stdout)

    def copy(self, name, destination):
        subprocess.run([
            "rsync", "-rt", "--checksum", "--partial", "--partial-dir=.rsync-partial",
            "--rsync-path", shlex.join(["flock", "-n", self.root.rstrip('/') + "/.transfer.lock", "rsync"]),
            "--protect-args", "--info=progress2", "--timeout=60", "-e", shlex.join(self.ssh),
            "--", f"{self.host}:{self.root.rstrip('/')}/{session_name(name)}/", str(destination) + "/",
        ], check=True)


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    if temporary.is_symlink():
        raise ValueError(f"Refusing symlink: {temporary}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def real_directory(path):
    if path.is_symlink():
        raise ValueError(f"Refusing symlink directory: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def transfer_lock(root):
    real_directory(root)
    lock_path = root / ".transfer.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"Another transfer is using {root}") from exc
        yield


def checked_path(root, *parts):
    for parent in (root, *root.parents):
        if parent.is_symlink():
            raise ValueError(f"Refusing symlink: {parent}")
    path = root
    for part in ("", *parts):
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Refusing symlink: {path}")
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path outside recording root: {path}")
    return path


def deletion_plan(root, name, *, remote=False, cache_only=False):
    """Capture exact paths and file identities before asking for confirmation."""
    name = session_name(name)
    parts = [(name,)] if remote else [("replay", name)] if cache_only else [
        ("raw", name), ("replay", name), (".incoming", name), ("transfers", name + ".json")]
    entries = []
    for components in parts:
        path = checked_path(root, *components)
        if not path.exists():
            continue
        if components[0] == "raw" or remote:
            metadata = json.loads((path / "session.json").read_text())
            if not isinstance(metadata, dict) or metadata.get("status") not in ("saved", "incomplete", "failed") or not metadata.get("closed_time_ns"):
                raise ValueError(f"Recording is not finalized: {name}")
        files = files_in(path) if path.is_dir() else [path]
        # Include directory identities so replacement/empty-directory changes invalidate confirmation.
        nodes = [path, *path.rglob("*")] if path.is_dir() else [path]
        identities = []
        for node in sorted(nodes):
            stat = node.stat()
            identities.append([str(node.relative_to(root)), stat.st_dev, stat.st_ino,
                               stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
        entries.append({"path": str(path.relative_to(root)), "bytes": sum(p.stat().st_size for p in files),
                        "fingerprint": hashlib.sha256(json.dumps(identities).encode()).hexdigest()})
    if not entries:
        raise ValueError(f"No matching data: {name}")
    return {"name": name, "cache_only": cache_only, "entries": entries}


def delete_recording(root, expected, *, remote=False):
    current = deletion_plan(root, expected["name"], remote=remote, cache_only=expected["cache_only"])
    if current != expected:
        raise ValueError("Data changed after confirmation; refresh and select again")
    for entry in current["entries"]:
        path = checked_path(root, *Path(entry["path"]).parts)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    return {"deleted": current["name"]}


def pull_one(remote, root, name):
    name = session_name(name)
    incoming = real_directory(root / ".incoming") / name
    target = real_directory(root / "raw") / name
    report_path = real_directory(root / "transfers") / (name + ".json")
    report = {"status": "transferring", "host": remote.host, "remote_root": remote.root,
              "session": name, "started_at": datetime.now(timezone.utc).isoformat()}
    try:
        print(f"[{name}] Checking source hashes...", flush=True)
        before = remote.query("snapshot", name)
        if target.exists() or target.is_symlink():
            if snapshot(target) != before:
                raise ValueError(f"Existing local session differs from robot; retained without overwrite: {target}")
            after = remote.query("snapshot", name)
            if before != after:
                raise ValueError("Source changed during verification; retry once recording is stable")
            print(f"[{name}] Already present; source and local hashes verified.", flush=True)
        else:
            real_directory(incoming)
            # Reject unexpected links before rsync can follow existing local paths.
            files_in(incoming)
            report["source"] = before
            write_json(report_path, report)
            print(f"[{name}] Downloading to {incoming}", flush=True)
            remote.copy(name, incoming)
            print(f"[{name}] Verifying local files and checking source again...", flush=True)
            local = snapshot(incoming)
            after = remote.query("snapshot", name)
            if before != after:
                raise ValueError("Source changed during transfer; partial copy retained for retry")
            if local != before:
                raise ValueError("Local file list or SHA256 differs from source; partial copy retained for retry")
            incoming.rename(target)
        report.update(status="complete", source=before, local_path=str(target),
                      completed_at=datetime.now(timezone.utc).isoformat())
        write_json(report_path, report)
        print(f"[{name}] Ready: {target}", flush=True)
        return target
    except (Exception, KeyboardInterrupt) as exc:
        report.update(status="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                      error=str(exc) or "Interrupted; rerun the same command to resume")
        write_json(report_path, report)
        raise


def select_sessions(rows, args):
    if args.session:
        name = session_name(args.session)
        matches = [row for row in rows if row["name"] == name]
        if not matches or matches[0]["status"] != "saved" or matches[0].get("error"):
            raise ValueError(f"Session is missing, unreadable or not saved: {name}")
        return [name]
    saved = sorted((row for row in rows if row["status"] == "saved" and not row.get("error")),
                   key=lambda row: (row["start_time_ns"], row["name"]))
    if not saved:
        raise ValueError("No saved recordings found")
    return [row["name"] for row in (saved[-1:] if args.latest else saved)]


def print_listing(rows, root):
    print("SESSION                          STATUS       START (local)        DURATION    SIZE MiB  LOCAL")
    for row in sorted(rows, key=lambda r: (r["start_time_ns"], r["name"])):
        name = row["name"]
        local = "missing"
        if SESSION_NAME.fullmatch(name):
            if (root / "raw" / name).exists():
                local = "present"
            elif (root / ".incoming" / name).exists():
                local = "partial"
        start = datetime.fromtimestamp(row["start_time_ns"] / 1e9).strftime("%Y-%m-%d %H:%M:%S") if row["start_time_ns"] else "-"
        duration = f"{row['duration_s']:.1f}s" if row["duration_s"] is not None else "-"
        size = f"{row['bytes'] / 1024**2:.1f}" if row["bytes"] is not None else "-"
        print(f"{name:32} {row['status']:12} {start:19} {duration:>9} {size:>11}  {local}")
        if row.get("error"):
            print(f"  {row['error']}")


def load_config(path, overrides=None, *, require_remote=True):
    config = json.loads(Path(path).expanduser().read_text())
    if not isinstance(config, dict) or not isinstance(config.get("local_root"), str):
        raise ValueError("Transfer config must contain local_root")
    for key, value in (overrides or {}).items():
        if value is not None:
            config[key] = value
    if require_remote:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", config["host"]):
            raise ValueError("host must be an SSH alias or user@hostname (no options or shell syntax)")
        if not isinstance(config["port"], int) or not 1 <= config["port"] <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if not isinstance(config["connect_timeout"], int) or config["connect_timeout"] <= 0:
            raise ValueError("connect_timeout must be a positive integer")
        if not Path(config["remote_root"]).is_absolute() or "\n" in config["remote_root"]:
            raise ValueError("remote_root must be an absolute path")
    return config


def local_root(config, project, override=None):
    configured_root = Path(config["local_root"]).expanduser()
    return (Path(override).expanduser() if override is not None else project / configured_root).absolute()


def main(argv=None):
    project = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=project / "configs/recording_transfer.json")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="List remote sessions without downloading")
    action.add_argument("--session", help="Pull one saved session by directory name")
    action.add_argument("--latest", action="store_true", help="Pull the newest saved session by start time")
    action.add_argument("--all", action="store_true", help="Pull all saved sessions, verifying existing copies")
    parser.add_argument("--host", help="SSH host alias or user@hostname")
    parser.add_argument("--port", type=int)
    parser.add_argument("--remote-root", help="Absolute recording root on robot")
    parser.add_argument("--local-root", type=Path, help="Local recordings root; CLI relative paths use current directory")
    parser.add_argument("--batch-mode", action="store_true", help="Disable SSH password/host-key prompts")
    parser.add_argument("--replay", action="store_true", help="Open the pulled session in Rerun")
    parser.add_argument("--mode", choices=("local", "web"), default="local", help="Viewer mode for --replay")
    args = parser.parse_args(argv)
    if args.replay and (args.list or args.all):
        parser.error("--replay requires --session or --latest")
    try:
        config = load_config(args.config, {key: getattr(args, key) for key in ("host", "port", "remote_root")})
        root = local_root(config, project, args.local_root)
        required = ("ssh",) if args.list else ("ssh", "rsync")
        for executable in required:
            if not shutil.which(executable):
                raise ValueError(f"Missing local executable: {executable}")
        remote = Remote(config, args.batch_mode)
        rows = remote.query("list")
        if args.list:
            print_listing(rows, root)
            return 0
        names = select_sessions(rows, args)
        failures, targets = [], []
        with transfer_lock(root):
            for name in names:
                try:
                    targets.append(pull_one(remote, root, name))
                except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                    print(f"[{name}] Failed: {exc}", file=sys.stderr)
                    failures.append(name)
        if failures:
            print(f"Failed sessions: {', '.join(failures)}. Rerun to retry; robot files are retained.", file=sys.stderr)
            return 1
        if args.replay:
            command = [str(project / "scripts/replay_recording.sh"), str(targets[0]),
                       "--output", str(root / "replay" / targets[0].name), "--mode", args.mode]
            print("Opening replay: " + shlex.join(command), flush=True)
            with transfer_lock(root):
                return subprocess.call(command)
        return 0
    except KeyboardInterrupt:
        print("Interrupted. Partial files are retained; rerun the same command to resume.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"Transfer failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--remote":
        try:
            print(json.dumps(remote_operation(*sys.argv[2:])))
        except (OSError, ValueError, TypeError) as error:
            print(f"Remote inspection failed: {error}", file=sys.stderr)
            raise SystemExit(1)
    else:
        raise SystemExit(main())
