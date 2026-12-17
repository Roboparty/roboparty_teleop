"""`rp-app auth sessions|kick` against a live app over the loopback admin channel (auth.md §5.2)."""

from __future__ import annotations

import io
from pathlib import Path
import socket

from fastapi.testclient import TestClient
import httpx
import pytest

from rp_app import auth_cli
from rp_app.config import AppConfig
from rp_app.main import build_parser
from support.api import Api


def parse(*argv: str):
    return build_parser().parse_args(list(argv))


def run_cli(client: TestClient, data_dir: Path, *argv: str, token: str | None = None) -> tuple[int, str, str]:
    """Run `rp-app auth ...` with its HTTP client pointed at ``client``'s app as a loopback peer."""

    def factory(_port: int, file_token: str) -> httpx.Client:
        # No `with`: entering a second TestClient would run the app lifespan (and the runtime) twice.
        admin = TestClient(client.app, client=("127.0.0.1", 50002))
        admin.headers["Authorization"] = f"Bearer {token or file_token}"
        return admin

    out = io.StringIO()
    err = io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("sys.stderr", err)
        code = auth_cli.run(parse("auth", *argv, "--data-dir", str(data_dir)), client_factory=factory, out=out)
    return code, out.getvalue(), err.getvalue()


# -- parsing ---------------------------------------------------------------------------------------------


def test_bare_rp_app_still_serves_and_auth_options_parse() -> None:
    serve = parse("--mock", "--port", "9001")
    assert serve.command is None and serve.mock is True and serve.port == 9001

    kick = parse("auth", "kick", "--account", "admin", "--all")
    assert kick.command == "auth" and kick.auth_command == "kick" and kick.scope == "all" and kick.session_id is None
    assert parse("auth", "kick", "--account", "admin").scope == "seat"
    assert parse("auth", "kick", "--session", "ses_1").session_id == "ses_1"

    # Backend-locating options work before or after the subcommand.
    assert parse("--mock", "auth", "sessions").mock is True
    late = parse("auth", "sessions", "--mock", "--port", "9002")
    assert late.mock is True and late.port == 9002


@pytest.mark.parametrize(
    "argv",
    [
        ("auth",),
        ("auth", "kick"),
        ("auth", "kick", "--session", "ses_1", "--account", "admin"),
        ("auth", "kick", "--account", "admin", "--all", "--scope", "seat"),
    ],
)
def test_ambiguous_or_incomplete_commands_are_usage_errors(argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        parse(*argv)
    assert exc.value.code == 2


# -- against a live app ------------------------------------------------------------------------------------


def test_sessions_lists_the_holder_and_the_read_only_place(anon_client: TestClient, mock_cfg: AppConfig) -> None:
    code, out, _ = run_cli(anon_client, mock_cfg.data_dir, "sessions")
    assert code == 0 and out.splitlines() == ["当前没有有效会话."]

    holder = Api(anon_client).login().json()
    other = TestClient(anon_client.app, client=("testclient", 50003))
    watcher = Api(other).login().json()
    assert watcher["mode"] == "watch"

    code, out, _ = run_cli(anon_client, mock_cfg.data_dir, "sessions")
    lines = out.splitlines()
    assert code == 0 and lines[0].split()[:3] == ["会话", "账号", "状态"]
    holder_row = next(line for line in lines if line.startswith(holder["session_id"]))
    watcher_row = next(line for line in lines if line.startswith(watcher["session_id"]))
    assert "操作 (离线, 宽限剩" in holder_row  # Logged in, stream not opened yet: the first-connect grace runs.
    assert "只读" in watcher_row
    assert lines[-1] == f"占用: admin → {holder['session_id']}"


def test_kick_account_ends_the_holder_session_and_frees_the_seat(client: TestClient, mock_cfg: AppConfig) -> None:
    holder = Api(client).session().json()["session_id"]
    code, out, _ = run_cli(client, mock_cfg.data_dir, "kick", "--account", "admin")
    assert code == 0
    assert out.splitlines() == [f"已踢出 1 个会话: {holder}", "账号已空闲, 其他页面可点击「在此处操作」."]
    assert Api(client).session().json()["code"] == "AUTH_SESSION_KICKED"

    code, out, _ = run_cli(client, mock_cfg.data_dir, "kick", "--account", "admin")
    assert code == 0 and out.strip() == "账号 admin 当前没有占用者, 未踢出任何会话."

    code, out, _ = run_cli(client, mock_cfg.data_dir, "sessions")
    assert out.splitlines() == ["当前没有有效会话.", "占用: admin → 空闲 (被踢出)"]


def test_kicking_an_unknown_session_reports_the_backend_error(client: TestClient, mock_cfg: AppConfig) -> None:
    code, out, err = run_cli(client, mock_cfg.data_dir, "kick", "--session", "ses_000000000000")
    assert code == auth_cli.EXIT_API_ERROR and out == ""
    assert err.splitlines() == [
        "错误: 会话 ses_000000000000 不存在, 已退出或已过期.",
        "处理: 请用 `rp-app auth sessions` 查看当前会话.",
    ]


def test_a_wrong_admin_token_is_refused(client: TestClient, mock_cfg: AppConfig) -> None:
    code, _, err = run_cli(client, mock_cfg.data_dir, "sessions", token="not-the-token")
    assert code == auth_cli.EXIT_API_ERROR
    assert err.startswith("错误: 管理接口 仅允许服务端本机调用并需携带有效管理令牌.")


# -- local failures -------------------------------------------------------------------------------------------


def test_missing_token_file_points_at_the_data_dir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = auth_cli.run(parse("auth", "sessions", "--data-dir", str(tmp_path)))
    err = capsys.readouterr().err
    assert code == auth_cli.EXIT_LOCAL_ERROR
    assert f"未找到管理令牌 {tmp_path / 'admin.token'}." in err and "--mock / --data-dir" in err


def test_no_backend_listening_is_a_clear_local_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "admin.token").write_text("tok", encoding="utf-8")
    with socket.socket() as probe:  # A port that was just free: nothing is listening on it.
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    code = auth_cli.run(parse("auth", "sessions", "--data-dir", str(tmp_path), "--port", str(port)))
    assert code == auth_cli.EXIT_LOCAL_ERROR
    assert f"无法连接后端 http://127.0.0.1:{port}." in capsys.readouterr().err


# -- rendering ----------------------------------------------------------------------------------------------------


def test_idle_seat_names_the_release_reason_and_the_session_that_can_auto_restore() -> None:
    lines = auth_cli.render_sessions(
        {"sessions": [], "seats": [{"account": "admin", "session_id": None, "last_holder": "ses_a", "release_reason": "offline"}]}
    )
    assert lines == ["当前没有有效会话.", "占用: admin → 空闲 (离线超时; ses_a 重连可自动恢复)"]


def test_table_columns_align_with_wide_characters() -> None:
    lines = auth_cli._table(["会话", "x"], [["ab", "1"], ["未知浏览器", "2"]])
    # Widest first cell is 10 display columns (5 CJK chars) + the 2-space gap: column 2 starts at 12 everywhere.
    assert [auth_cli._width(line[: line.rindex(" ") + 1]) for line in lines] == [12, 12, 12]
