"""POSIX-only adapter for rp_teleop's recording CLI and transfer implementation."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    if os.name != "posix":
        raise SystemExit("recording worker requires POSIX")
    request_path = Path(os.path.abspath(args.input))
    result_path = Path(os.path.abspath(args.result))
    runtime = Path(os.path.abspath(request_path.parent))
    if Path(args.input).is_symlink() or Path(args.result).is_symlink() or request_path.is_symlink() or result_path.is_symlink() or runtime.is_symlink() or not request_path.is_file():
        raise ValueError("Unsafe worker runtime path")
    if result_path.parent != runtime or request_path.parent != runtime:
        raise ValueError("Worker runtime files must share the configured runtime directory")
    request = json.loads(request_path.read_text(encoding="utf-8"))
    teleop_dir = Path(request["teleop_dir"]).resolve(strict=True)
    cli_path = (teleop_dir / "src/rp_teleop/recording/cli.py").resolve(strict=True)
    if not cli_path.is_relative_to(teleop_dir):
        raise ValueError("Recording CLI path outside configured project")
    cli = load(cli_path, "rp_recording_cli_webui")
    transfer = cli.transfer
    config_path = Path(request["config"]).resolve(strict=True)
    if not config_path.is_relative_to(teleop_dir):
        raise ValueError("Transfer config outside configured project")
    config = transfer.load_config(config_path, require_remote=request.get("location") == "robot")
    config_identity_value = config_identity(config, transfer.local_root(config, teleop_dir, request.get("local_root")))
    root = transfer.local_root(config, teleop_dir, request.get("local_root"))
    if root == Path(root.anchor) or root.is_symlink():
        raise ValueError("Unsafe recording root")
    op, location, name = request["op"], request.get("location", "local"), request.get("name")
    remote = None
    if location == "robot":
        if not (shutil_which("ssh")):
            raise ValueError("Missing local executable: ssh")
        remote = transfer.Remote(config, batch_mode=True)
        remote.ssh += ["-o", "StrictHostKeyChecking=yes"]
    if op == "refresh":
        if remote:
            rows = remote.query("list")
            for row in rows:
                row["local_copy"] = local_copy(cli, root, row, remote)
        else:
            rows = cli.managed_local_rows(root)
            # Lets the page disable "清缓存" when there is nothing to clean.
            for row in rows:
                row["has_cache"] = transfer.checked_path(root, "replay", row["name"]).exists()
        result = {"rows": rows, "root": str(root), "location": location}
    elif op == "download":
        if remote is None:
            raise ValueError("Download requires robot location")
        if not shutil_which("rsync"):
            raise ValueError("Missing local executable: rsync")
        transfer.session_name(name)
        with transfer.transfer_lock(root):
            # For an existing copy pull_one only re-verifies hashes (./record prints "Already present").
            existing = root / "raw" / name
            present = existing.exists() or existing.is_symlink()
            target = transfer.pull_one(remote, root, name)
        result = {"downloaded": name, "path": str(target), "already_present": present}
    elif op == "preview":
        transfer.session_name(name)
        with transfer.transfer_lock(root):
            if remote:
                plan = remote.query("delete-plan", name)
                # ./record lists the local copy before confirming a robot deletion.
                copy = local_copy(cli, root, {"name": name}, remote)
            else:
                plan = transfer.deletion_plan(root, name, cache_only=bool(request.get("cache_only")))
        result = {"plan": plan, "root": str(root), "config_id": config_identity_value}
        if remote:
            result["local_copy"] = copy
    elif op == "delete":
        expected = request["plan"]
        if config_identity_value != request.get("config_id"):
            raise ValueError("Transfer configuration changed after preview")
        with transfer.transfer_lock(root):
            if remote:
                deleted = remote.query("delete", json.dumps(expected))
            else:
                deleted = transfer.delete_recording(root, expected)
        result = deleted
    elif op == "replay":
        transfer.session_name(name)
        with transfer.transfer_lock(root):
            rows = cli.local_sessions(root)
            selected = transfer.select_sessions(rows, argparse.Namespace(session=name, latest=False))[0]
            session = root / "raw" / selected
            output = root / "replay" / selected
            output.parent.mkdir(parents=True, exist_ok=True)
            command = [str(teleop_dir / "scripts/replay_recording.sh"), str(session),
                       "--output", str(output), "--mode", "web"]
            # Keep all conversion/signature decisions in the existing CLI. The
            # adapter only runs terminal commands and translates their outcome.
            deadline = time.monotonic() + float(request.get("ready_timeout", 50))
            code, diagnostic = run_logged([*command, "--save-only"], deadline)
            if code:
                error = ("cache_conflict" if "Output exists but is incomplete or has different inputs/options:"
                         in diagnostic else "prepare_failed")
                publish_result(result_path, {"error": error})
                return 1
            decoder = teleop_dir / ".venv-replay/bin/rerun"
            if not decoder.is_file():
                publish_result(result_path, {"error": "decoder_missing"})
                return 1
            # Hash/signature validity is not SDK decode compatibility. Ask the
            # installed decoder, never reimplement RRD parsing or delete cache.
            code, _ = run_logged([str(decoder), "rrd", "verify", str(output / "replay.rrd")], deadline)
            if code:
                publish_result(result_path, {"error": "rrd_incompatible"})
                return 1
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            import queue
            import re
            import threading
            lines = queue.Queue(maxsize=128)
            def read_output():
                for line in iter(lambda: proc.stdout.readline(8192), ""):
                    # Parent captures this bounded stream into the task log.
                    print(line, end="", flush=True)
                    try:
                        lines.put_nowait(line)
                    except queue.Full:
                        pass
                try:
                    lines.put_nowait(None)
                except queue.Full:
                    pass
            threading.Thread(target=read_output, daemon=True).start()
            text, candidate, url = "", None, None
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    line = lines.get(timeout=.1)
                except queue.Empty:
                    line = ""
                if line is None:
                    break
                if line:
                    text = (text + line)[-12000:]
                    match = re.search(r"^Viewer:\s+(http://(?:127\.0\.0\.1|localhost):\d+[^\s\"'<>]*)", line)
                    if match:
                        candidate = match.group(1)
                if candidate and viewer_ready(candidate):
                    url = candidate
                    break
            if not url:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                publish_result(result_path, {"error": "viewer_timeout"})
                return 1
            result = {"ready": True, "url": url, "pid": proc.pid, "output": str(output)}
            temporary = result_path.with_name(result_path.name + ".tmp")
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(result, stream)
            temporary.replace(result_path)
            try:
                while proc.poll() is None:
                    time.sleep(.25)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            return proc.returncode or 0
    else:
        raise ValueError("Unknown operation")
    temporary = result_path.with_name(result_path.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False)
    temporary.replace(result_path)
    return 0


def publish_result(path, result):
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False)
    temporary.replace(path)


def run_logged(command, deadline):
    """Stream diagnostics into the parent's bounded log; retain only a short tail."""
    import threading
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = [""]
    def read():
        for line in iter(lambda: proc.stdout.readline(8192), ""):
            print(line, end="", flush=True)
            tail[0] = (tail[0] + line)[-12000:]
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        code = proc.wait(timeout=max(.01, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        print("Replay preparation timed out", flush=True)
        code = 124
    finally:
        reader.join(timeout=1)
        if not reader.is_alive():
            proc.stdout.close()
    return code, tail[0]


def local_copy(cli, root, row, remote):
    """The "本机副本" column of ./record's robot menu, from the CLI's own check."""
    try:
        return cli.backup_label(root, row, remote)
    except (OSError, ValueError):
        return "不可读取"


def config_identity(config, root):
    return {key: config.get(key) for key in ("host", "port", "connect_timeout", "remote_root", "local_root")} | {"resolved_local_root": str(root)}


def shutil_which(name):
    import shutil
    return shutil.which(name)


def viewer_ready(url):
    try:
        with urllib.request.urlopen(url, timeout=.4) as response:
            return 200 <= response.status < 400
    except Exception:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
