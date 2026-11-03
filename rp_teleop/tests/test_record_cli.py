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


def test_default_replay_uses_recording_time_not_name_and_stays_offline(local, monkeypatch):
    root, config = local
    commands = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: commands.append(command) or 0)
    monkeypatch.setattr(cli.transfer, "Remote", lambda *_: pytest.fail("Offline replay attempted SSH"))
    assert cli.main(["--config", str(config), "replay", "--save-only"]) == 0
    assert commands[0] == [str(PROJECT / "scripts/replay_recording.sh"), str(root / "raw/a_new"),
                           "--output", str(root / "replay/a_new"), "--mode", "local", "--save-only"]


def test_explicit_replay_and_overrides_after_subcommand(local, tmp_path, monkeypatch):
    root, config = local
    commands = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: commands.append(command) or 0)
    output = tmp_path / "alternate cache"
    assert cli.main(["replay", "z_old", "--config", str(config), "--output", str(output),
                     "--mode", "web", "--preview-width", "1920"]) == 0
    assert commands[0][1:] == [str(root / "raw/z_old"), "--output", str(output), "--mode", "web",
                               "--preview-width", "1920"]


def test_missing_or_active_replay_never_starts_viewer(local, monkeypatch):
    _, config = local
    monkeypatch.setattr(cli.subprocess, "call", lambda *_: pytest.fail("Viewer should not start"))
    for session in ("active", "missing", "../escape", "broken"):
        assert cli.main(["replay", session, "--config", str(config)]) == 1


def test_pull_defaults_and_remote_listing_forward_configuration(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.transfer, "main", lambda options: calls.append(options) or 0)
    assert cli.main(["--host", "my-robot", "pull", "--local-root", "/data/records"]) == 0
    assert calls[-1][-1] == "--latest" and "--replay" not in calls[-1]
    assert calls[-1][calls[-1].index("--host") + 1] == "my-robot"
    assert cli.main(["pull", "example", "--replay"]) == 0
    assert calls[-1][-5:] == ["--session", "example", "--replay", "--mode", "local"]
    assert cli.main(["pull", "--all"]) == 0 and calls[-1][-1] == "--all"
    assert cli.main(["list", "--remote", "--batch-mode"]) == 0
    assert calls[-1][-2:] == ["--batch-mode", "--list"]
    before = len(calls)
    assert cli.main(["pull", "example", "--all"]) == 1
    assert cli.main(["pull", "--all", "--replay"]) == 1
    assert len(calls) == before


def test_menu_selection_uses_same_dispatch_and_preserves_config(local, monkeypatch):
    root, config = local
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    choices = iter(["6", "2", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    commands = []
    monkeypatch.setattr(cli.subprocess, "call", lambda command: commands.append(command) or 0)
    assert cli.main(["--config", str(config)]) == 0
    # Only saved readable sessions are numbered, newest first.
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
    result = subprocess.run([str(PROJECT / "record"), "list", "--config", str(config)],
                            cwd=tmp_path, text=True, capture_output=True, check=True)
    assert str(root / "raw") in result.stdout and "a_new" in result.stdout
    result = subprocess.run([str(PROJECT / "record")], input="", text=True, capture_output=True, check=True)
    assert "list,pull,replay" in result.stdout


def test_config_relative_root_is_project_relative_and_cli_override_is_cwd_relative(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"local_root": "recordings"}))
    parser = cli.make_parser()
    monkeypatch.chdir(tmp_path)
    assert cli.root_for(parser.parse_args(["--config", str(config), "list"])) == PROJECT / "recordings"
    args = parser.parse_args(["--config", str(config), "list", "--local-root", "other"])
    assert cli.root_for(args) == tmp_path / "other"
