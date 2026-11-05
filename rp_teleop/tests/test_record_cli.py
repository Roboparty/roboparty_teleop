"""Unified CLI selection, defaults and interactive/offline boundaries."""

import importlib.util
import json
from pathlib import Path
import subprocess

import pytest


PROJECT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("record_cli", PROJECT / "src/rp_teleop/recording/cli.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.fixture
def local(tmp_path):
    root = tmp_path / "recordings with spaces"
    for name, start, status in (("z_old", 1, "saved"), ("a_new", 3, "saved"), ("active", 5, "recording")):
        directory = root / "raw" / name
        directory.mkdir(parents=True)
        (directory / "session.json").write_text(json.dumps({
            "status": status, "start_time_ns": start * 10**9, "closed_time_ns": (start + 1) * 10**9,
        }))
    broken = root / "raw/broken"
    broken.mkdir()
    (broken / "session.json").write_text("[]")
    # Offline commands must work even without robot configuration or SSH.
    config = tmp_path / "local.json"
    config.write_text(json.dumps({"local_root": str(root)}))
    return root, config


def test_selected_replay_stays_offline(local, monkeypatch):
    root, config = local
    commands = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: commands.append(command) or 0)
    monkeypatch.setattr(cli.transfer, "Remote", lambda *_: pytest.fail("Offline replay attempted SSH"))
    args = cli.make_parser().parse_args(["--config", str(config)])
    assert cli.replay_selected(args, "a_new") == 0
    assert commands[0] == [str(PROJECT / "scripts/replay_recording.sh"), str(root / "raw/a_new"),
                           "--output", str(root / "replay/a_new"), "--mode", "local"]


@pytest.mark.parametrize("command", ["list", "pull", "replay"])
def test_old_subcommands_rejected(command):
    with pytest.raises(SystemExit) as exc:
        cli.main([command])
    assert exc.value.code == 2


def test_missing_or_active_replay_never_starts_viewer(local, monkeypatch):
    _, config = local
    monkeypatch.setattr(cli.subprocess, "call", lambda *_: pytest.fail("Viewer should not start"))
    args = cli.make_parser().parse_args(["--config", str(config)])
    for session in ("active", "missing", "../escape", "broken"):
        with pytest.raises(ValueError):
            cli.replay_selected(args, session)


def test_menu_selection_uses_same_dispatch_and_preserves_config(local, monkeypatch):
    root, config = local
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    choices = iter(["2", "1", "3", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    commands = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: commands.append(command) or 0)
    assert cli.main(["--config", str(config)]) == 0
    # The displayed list includes active sessions; selection keeps its original numbering.
    assert commands[0][1] == str(root / "raw/z_old")


def test_menu_invalid_input_empty_list_and_eof(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"local_root": str(tmp_path / "empty")}))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    choices = iter(["bad", "6"])

    def answer(_):
        try:
            return next(choices)
        except StopIteration:
            raise EOFError()

    monkeypatch.setattr("builtins.input", answer)
    assert cli.main(["--config", str(config)]) == 0


def test_shell_entry_from_another_directory_and_noninteractive_help(local, tmp_path):
    root, config = local
    result = subprocess.run([str(PROJECT / "record"), "--config", str(config)],
                            cwd=tmp_path, input="", text=True, capture_output=True, check=True)
    assert "No subcommands are supported" in result.stdout
    assert "{list,pull,replay}" not in result.stdout


def test_config_relative_root_is_project_relative_and_cli_override_is_cwd_relative(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"local_root": "recordings"}))
    parser = cli.make_parser()
    monkeypatch.chdir(tmp_path)
    assert cli.root_for(parser.parse_args(["--config", str(config)])) == PROJECT / "recordings"
    args = parser.parse_args(["--config", str(config), "--local-root", "other"])
    assert cli.root_for(args) == tmp_path / "other"


def test_selection_ranges_and_single():
    rows = [{"name": str(i)} for i in range(6)]
    assert cli.select_rows("1 3-5 3", rows) == [rows[i] for i in (0, 2, 3, 4)]
    assert cli.select_rows("all", rows) == rows
    assert cli.select_rows("0", rows) == []
    for selection in ("", "7", "0-2", "5-2", "1;rm", "1-99999999"):
        with pytest.raises(ValueError):
            cli.select_rows(selection, rows)
    with pytest.raises(ValueError):
        cli.select_rows("1 2", rows, single=True)


def test_local_delete_confirmation_and_cache_only(local, monkeypatch):
    root, _ = local
    cache = root / "replay/a_new"
    cache.mkdir(parents=True)
    (cache / "replay.rrd").write_bytes(b"cache")
    row = next(r for r in cli.local_sessions(root) if r["name"] == "a_new")
    monkeypatch.setattr("builtins.input", lambda _: "")
    cli.delete_selected(root, [row])
    assert cache.exists() and (root / "raw/a_new").exists()
    monkeypatch.setattr("builtins.input", lambda _: "Y")
    cli.delete_selected(root, [row], cache_only=True)
    assert not cache.exists() and (root / "raw/a_new").exists()
    cli.delete_selected(root, [row])
    assert not (root / "raw/a_new").exists()
    assert (root / "raw/z_old").exists()


def test_partial_and_orphan_cache_visible(local):
    root, _ = local
    (root / ".incoming/partial").mkdir(parents=True)
    (root / "replay/orphan").mkdir(parents=True)
    names = {r["name"] for r in cli.managed_local_rows(root)}
    assert {"partial", "orphan", "a_new"} <= names


def test_local_menu_never_connects_remote(local, monkeypatch):
    _, config = local
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.transfer, "Remote", lambda *_: pytest.fail("Unexpected SSH"))
    choices = iter(["2", "r", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    assert cli.main(["--config", str(config)]) == 0


def test_remote_failure_returns_to_main_menu(local, monkeypatch):
    _, config = local
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    choices = iter(["1", "2", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    assert cli.main(["--config", str(config)]) == 0


def test_remote_menu_download_multiple_and_delete(tmp_path, monkeypatch):
    robot = tmp_path / "robot"
    robot.mkdir()
    for name, status in (("one", "saved"), ("two", "saved"), ("active", "recording")):
        path = robot / name
        path.mkdir()
        (path / "session.json").write_text(json.dumps({"status": status, "start_time_ns": 1,
                                                       "closed_time_ns": 2 if status == "saved" else None}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"local_root": str(tmp_path / "local"), "host": "fake",
                                 "remote_root": str(robot), "port": 22, "connect_timeout": 1}))

    class FakeRemote:
        host = "fake"
        root = str(robot)

        def __init__(self, *_):
            pass

        def query(self, operation, name=None):
            return cli.transfer.remote_operation(operation, self.root, name)

    monkeypatch.setattr(cli.transfer, "Remote", FakeRemote)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    calls = []
    monkeypatch.setattr(cli.transfer, "main", lambda options: calls.append(options) or 0)
    # Sorted: two, one, active. Download all skips active, then delete the first two.
    choices = iter(["1", "1", "all", "3", "1-2", "y", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    assert cli.main(["--config", str(config)]) == 0
    assert [call[-1] for call in calls] == ["two", "one"]
    assert not (robot / "one").exists() and not (robot / "two").exists()
    assert (robot / "active").exists()


def test_local_menu_delete_and_refresh(local, monkeypatch, capsys):
    root, config = local
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    choices = iter(["2", "2", "2", "y", "0", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    assert cli.main(["--config", str(config)]) == 0
    assert not (root / "raw/a_new").exists()
    assert "已删除：a_new" in capsys.readouterr().out
