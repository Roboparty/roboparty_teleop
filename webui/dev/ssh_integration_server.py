"""Disposable loopback SSH + real WebUI data adapter, started by preview_start.

Run with: uv run --project webui --with asyncssh python webui/dev/ssh_integration_server.py
Never reads real SSH credentials or recording roots. Production transfer/CLI sources
are copied unchanged to a temporary project to satisfy the worker's config boundary.
The console's teleop/device services are mock; ONLY data operations use real workers,
OpenSSH, SSH authentication, remote Python and rsync. No robot commands are enabled.
"""
import asyncio
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

import asyncssh
import uvicorn

WEBUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEBUI))
from rp_webui import modes
from rp_webui.app import create_app
from rp_webui.data import DataService

HTTP_PORT, SSH_PORT, STALL_PORT = 18092, 18222, 18223
NAME = "ssh_linux_fixture"


def prepare(base):
    real_ssh = shutil.which("ssh")
    if not real_ssh or not shutil.which("rsync"):
        raise RuntimeError("OpenSSH client and rsync are required")
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    client_key = asyncssh.generate_private_key("ssh-ed25519")
    wrong_key = asyncssh.generate_private_key("ssh-ed25519")
    for name, key in (("identity", client_key), ("wrong_identity", wrong_key)):
        (base / name).write_bytes(key.export_private_key("openssh"))
        (base / name).chmod(0o600)
    public = host_key.export_public_key("openssh").decode().strip()
    (base / "known_hosts").write_text(f"[127.0.0.1]:{SSH_PORT} {public}\n")
    (base / "unknown_hosts").touch()
    (base / "changed_hosts").write_text(
        f"[127.0.0.1]:{SSH_PORT} {wrong_key.export_public_key('openssh').decode().strip()}\n")
    (base / "mode").write_text("ok")
    remote, local = base / "remote", base / "local"
    session = remote / NAME
    (session / "bag").mkdir(parents=True)
    (session / "session.json").write_text(json.dumps({
        "status": "saved", "start_time_ns": 1000000000, "closed_time_ns": 3000000000}))
    (session / "bag/metadata.yaml").write_text("rosbag2_bagfile_information: {}\n")
    # Transfer bytes only, deliberately not a replay fixture.
    (session / "bag/fixture.mcap").write_bytes(bytes(range(256)) * 8192)
    (remote / "keep_sentinel").mkdir()
    (remote / "keep_sentinel/sentinel").write_text("keep")
    project = base / "project"
    src = project / "src/rp_teleop/recording"
    src.mkdir(parents=True)
    for name in ("cli.py", "transfer.py"):
        shutil.copy2(modes.TELEOP_DIR / "src/rp_teleop/recording" / name, src / name)
    config = project / "transfer.json"
    config.write_text(json.dumps({"host": "fixture@127.0.0.1", "port": SSH_PORT,
        "connect_timeout": 1, "remote_root": str(remote), "local_root": str(local)}))
    bin_dir = base / "bin"
    bin_dir.mkdir()
    # Test-only transport configuration: real OpenSSH, no user's SSH config/agent.
    wrapper = f'''#!{sys.executable}
import os, pathlib, sys
base = pathlib.Path({str(base)!r})
args = sys.argv[1:]
direct = "fixture@127.0.0.1" in args
rsync = "127.0.0.1" in args and "-l" in args and args[args.index("-l") + 1] == "fixture"
if not (direct or rsync):
    raise SystemExit("test transport rejects non-loopback targets")
mode = (base / "mode").read_text().strip()
known = {{"unknown": "unknown_hosts", "changed": "changed_hosts"}}.get(mode, "known_hosts")
identity = "wrong_identity" if mode == "auth" else "identity"
if mode == "stall":
    args[args.index("-p") + 1] = {str(STALL_PORT)!r}
os.execv({real_ssh!r}, [{real_ssh!r}, "-F", "/dev/null", "-o", "IdentityAgent=none",
    "-o", "IdentitiesOnly=yes", "-o", "GlobalKnownHostsFile=/dev/null", "-o",
    "UserKnownHostsFile=" + str(base / known), "-i", str(base / identity), *args])
'''
    (bin_dir / "ssh").write_text(wrapper)
    (bin_dir / "ssh").chmod(0o700)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
    modes.RUNTIME_DIR = base / "runtime"
    modes.RUNTIME_DIR.mkdir()
    modes.LOG_DIR = base / "logs"
    modes.LOG_DIR.mkdir()
    return host_key, client_key, project, config


async def main():
    with tempfile.TemporaryDirectory(prefix="rp-webui-ssh-") as temporary:
        base = Path(temporary)
        host_key, client_key, project, config = prepare(base)
        children = set()
        class Auth(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True
            def public_key_auth_supported(self):
                return True
            def validate_public_key(self, username, key):
                return username == "fixture" and key == client_key.convert_to_public()

        async def command(process):
            child = None
            tasks = []
            try:
                argv = shlex.split(process.command or "")
                root = str(base / "remote")
                is_query = (len(argv) in (5, 6) and argv[:3] == ["python3", "-", "--remote"]
                            and argv[3] in ("list", "snapshot", "delete-plan", "delete") and argv[4] == root)
                is_rsync = (len(argv) > 6 and argv[:4] == ["flock", "-n", root + "/.transfer.lock", "rsync"]
                            and "--server" in argv and "--sender" in argv)
                # --protect-args sends the source path inside rsync's protocol;
                # the test client supplies only the disposable fixture root.
                if not (is_query or is_rsync):
                    process.stderr.write(b"fixture command rejected\n")
                    process.exit(126)
                    return
                if (base / "mode").read_text().strip() == "permission":
                    process.stderr.write(b"Permission denied: controlled fixture\n")
                    process.exit(13)
                    return
                if (base / "mode").read_text().strip() == "hang":
                    await asyncio.sleep(120)
                child = await asyncio.create_subprocess_exec(*argv, cwd=base,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)
                children.add(child)
                async def stdin():
                    try:
                        while data := await process.stdin.read(65536):
                            child.stdin.write(data)
                            await child.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError, asyncssh.Error):
                        pass
                    finally:
                        child.stdin.close()
                async def output(reader, writer):
                    while data := await reader.read(65536):
                        writer.write(data)
                        await writer.drain()
                tasks = [asyncio.create_task(stdin()),
                         asyncio.create_task(output(child.stdout, process.stdout)),
                         asyncio.create_task(output(child.stderr, process.stderr))]
                code = await child.wait()
                await asyncio.gather(*tasks[1:])
                process.exit(code)
            except (asyncssh.Error, ConnectionError):
                pass
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if child:
                    if child.returncode is None:
                        child.kill()
                        await child.wait()
                    children.discard(child)

        async def stalled(reader, writer):
            try:
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()

        app = create_app(port=HTTP_PORT, mock=True)
        hub = app.app.state.hub
        hub.data = DataService(hub.jobs, hub.emit, mock=False)
        def request(path, payload):
            with path.open("x") as stream:
                json.dump({**payload, "teleop_dir": str(project), "config": str(config)}, stream)
        hub.data._request = request
        ssh = await asyncssh.create_server(Auth, "127.0.0.1", SSH_PORT,
            server_host_keys=[host_key], process_factory=command, encoding=None)
        stall = await asyncio.start_server(stalled, "127.0.0.1", STALL_PORT)
        state = WEBUI / "runtime/ssh-integration.json"
        state.write_text(json.dumps({"base": str(base), "http_port": HTTP_PORT, "ssh_port": SSH_PORT,
            "session": NAME, "pid": os.getpid()}))
        print(f"SSH fixture ready: loopback only; disposable root {base}", flush=True)
        try:
            await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=HTTP_PORT, log_level="info")).serve()
        finally:
            ssh.close()
            stall.close()
            await ssh.wait_closed()
            await stall.wait_closed()
            for child in list(children):
                if child.returncode is None:
                    child.kill()
                    await child.wait()
            state.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
