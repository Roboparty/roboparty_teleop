"""Guarded board-side service lifecycle over SSH (check sessions, start/stop rp1_teleop).

Design aligned with origin/dev/webui's validated robot start/stop contract and app-design
safety boundaries:
- Fixed whitelisted SSH operations only (BatchMode=yes, StrictHostKeyChecking=yes).
- Interactive PTY (-tt) is used exclusively when passing a one-time sudo password to
  `./tools/start_rp1_teleop.sh`; only the exit status is logged for that subprocess.
- Fresh `screen -ls` pre-check refuses duplicate starts whenever any target session
  is already running.
- Never auto-retries on timeout: marks state/result as "unknown" and surfaces log path.
- Screen sessions are duplicate-start protection only, never evidence of component health.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import re
import shlex
import time
from typing import Any, Callable

from ..config import RobotConfig
from .board_diagnostics import (
    InteractiveSudoResponder,
    LOG_MARKER_PREFIX,
    SAFE_DIAG_SESSIONS,
    append_start_diagnostics,
    extract_session_log_failure,
    extract_start_failure,
    parse_session_log_tails,
)
from .ssh import (
    CommandRunResult,
    build_remote_ros_prefix,
    build_ssh_argv,
    format_ssh_target,
    maybe_await,
    new_log_path,
    run_interactive_command,
    run_managed_command,
    ssh_failure_message,
    utc_now,
    validate_remote_path,
)


SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def validate_session_name(name: str) -> str:
    if not isinstance(name, str) or not SESSION_NAME_RE.fullmatch(name):
        raise ValueError(f"板端 screen 会话名配置不合法: {name!r}")
    return name


def validate_password(password: str | None) -> str | None:
    if password is None:
        return None
    if not isinstance(password, str) or not password or len(password) > 256 or any(c in password for c in "\r\n\x00"):
        raise ValueError("机器人密码格式无效")
    return password


def summarize_board_sessions(sessions: dict[str, bool], *, prefix: str = "") -> tuple[str, str]:
    """Derive board session aggregate state (unknown/stopped/partial/running) and operator summary."""
    if not sessions:
        return "unknown", f"{prefix}未配置目标板端 screen 会话"
    alive = sum(1 for running in sessions.values() if running)
    total = len(sessions)
    if alive == 0:
        return "stopped", f"{prefix}SSH 已连通, 未发现运行中的板端 screen 会话"
    if alive == total:
        return "running", f"{prefix}SSH 已连通, {alive}/{total} 个板端 screen 会话在运行 (screen 不代表组件健康)"
    missing = [name for name, running in sessions.items() if not running]
    return "partial", f"{prefix}SSH 已连通, 仅部分会话在运行 (缺少: {', '.join(missing)})"


@dataclass
class BoardSessionFact:
    ssh_ok: bool | None = None  # None = never checked
    sessions_known: bool = False
    sessions: dict[str, bool] = field(default_factory=dict)
    state: str = "unknown"  # unknown | stopped | partial | running
    checked_at: str = ""
    message: str = ""
    log_path: str | None = None


@dataclass
class BoardServiceOutcome:
    action: str  # check | start | stop
    label: str
    status: str  # succeeded | failed | unknown
    message: str
    updated_at: str
    log_path: str | None = None
    sessions: dict[str, bool] = field(default_factory=dict)
    ego: bool | None = None


class BoardServiceManager:
    """Manages SSH session inspection and guarded start/stop of board-side teleop services."""

    def __init__(
        self,
        robot: RobotConfig,
        *,
        log_dir: Path | None = None,
        command_runner: Callable[[list[str], float, str], Any] | None = None,
        interactive_runner: Callable[[list[str], Callable[[str], bytes | None], float, str], Any] | None = None,
    ) -> None:
        self.robot = robot
        self.log_dir = log_dir
        self._command_runner = command_runner
        self._interactive_runner = interactive_runner
        self._op_lock = asyncio.Lock()

    def _validated_sessions(self) -> tuple[str, ...]:
        sessions = tuple(validate_session_name(s) for s in self.robot.sessions)
        if not sessions:
            raise ValueError("机器人 screen 会话配置为空")
        return sessions

    @staticmethod
    def _unknown_fact(
        checked_at: str,
        message: str,
        *,
        log_path: str | None = None,
        ssh_ok: bool | None = False,
        sessions: dict[str, bool] | None = None,
    ) -> BoardSessionFact:
        return BoardSessionFact(
            ssh_ok=ssh_ok,
            sessions_known=False,
            sessions=dict(sessions) if sessions else {},
            state="unknown",
            checked_at=checked_at,
            message=message,
            log_path=log_path,
        )

    @staticmethod
    def _start_outcome(
        status: str,
        message: str,
        *,
        fact: BoardSessionFact,
        ego: bool,
        log_path: str | None = None,
    ) -> BoardServiceOutcome:
        return BoardServiceOutcome(
            action="start",
            label="启动板端服务",
            status=status,
            message=message,
            updated_at=utc_now(),
            log_path=fact.log_path if log_path is None else log_path,
            sessions=dict(fact.sessions),
            ego=ego,
        )

    @staticmethod
    def _stop_outcome(
        status: str,
        message: str,
        *,
        fact: BoardSessionFact,
        log_path: str | None = None,
    ) -> BoardServiceOutcome:
        return BoardServiceOutcome(
            action="stop",
            label="停止板端服务",
            status=status,
            message=message,
            updated_at=utc_now(),
            log_path=fact.log_path if log_path is None else log_path,
            sessions=dict(fact.sessions),
        )

    async def _run_command(
        self,
        argv: list[str],
        *,
        timeout_s: float,
        log_name: str,
        persist_log: bool = True,
    ) -> CommandRunResult:
        if self._command_runner is not None:
            return await maybe_await(self._command_runner(argv, timeout_s, log_name))
        log_path = new_log_path(self.log_dir, log_name) if persist_log else None
        return await run_managed_command(argv, timeout_s=timeout_s, log_path=log_path)

    async def _run_interactive(
        self,
        argv: list[str],
        *,
        responder: Callable[[str], bytes | None],
        timeout_s: float,
        log_name: str,
    ) -> CommandRunResult:
        if self._interactive_runner is not None:
            return await maybe_await(self._interactive_runner(argv, responder, timeout_s, log_name))
        log_path = new_log_path(self.log_dir, log_name)
        return await run_interactive_command(argv, responder=responder, timeout_s=timeout_s, log_path=log_path)

    async def _inspect_missing_session_logs(
        self,
        deploy: str,
        missing_sessions: list[str],
        *,
        max_age_s: int | None = None,
    ) -> dict[str, str]:
        inspectable = [s for s in missing_sessions if s in SAFE_DIAG_SESSIONS]
        if not inspectable:
            return {}
        cmds: list[str] = ["now=$(date +%s)"]
        base = deploy.rstrip("/")
        for name in inspectable:
            validated = validate_session_name(name)
            quoted = shlex.quote(f"{base}/log/teleop/{validated}.log")
            if max_age_s is not None:
                freshness_guard = (
                    f"mt=$(stat -c %Y {quoted} 2>/dev/null || echo 0); "
                    f"if [ $((now - mt)) -le {int(max_age_s)} ]; then "
                )
                freshness_end = "; fi"
            else:
                freshness_guard = ""
                freshness_end = ""
            cmds.append(
                f"if [ -f {quoted} ]; then "
                f"{freshness_guard}"
                f"printf '{LOG_MARKER_PREFIX}{validated}\\n'; "
                f"tail -n 30 {quoted} 2>/dev/null || true; "
                f"printf '\\n'{freshness_end}; fi"
            )
        try:
            res = await self._run_command(
                build_ssh_argv(self.robot, "; ".join(cmds)),
                timeout_s=min(self.robot.service_check_timeout_s, 10.0),
                log_name="board-diag",
                persist_log=False,
            )
        except (OSError, ValueError):
            return {}
        if res.timed_out or res.returncode != 0:
            return {}
        return parse_session_log_tails(res.stdout or "")

    async def _diagnose_start_failure(
        self,
        *,
        res: CommandRunResult,
        after: BoardSessionFact,
        deploy: str,
        ego: bool,
        start_mono: float,
        used_password: bool,
        diag_hints: list[str],
    ) -> str:
        elapsed_window_s = max(30, int(time.monotonic() - start_mono) + 15)
        sessions_ready = bool(after.ssh_ok and after.sessions_known)
        alive_sessions = [name for name, alive in after.sessions.items() if alive] if sessions_ready else []
        missing_sessions = [name for name, alive in after.sessions.items() if not alive] if sessions_ready else []

        # Only tail logs for sessions that could plausibly have run during this attempt.
        diag_candidates = [
            name
            for name in missing_sessions
            if after.ssh_ok
            and name in SAFE_DIAG_SESSIONS
            and (alive_sessions or any(name in h for h in diag_hints))
        ]
        session_tails = (
            await self._inspect_missing_session_logs(deploy, diag_candidates, max_age_s=elapsed_window_s)
            if diag_candidates
            else {}
        )
        session_errors = [
            err
            for name in missing_sessions
            if name in session_tails
            and (err := extract_session_log_failure(name, session_tails[name], ego=ego))
        ]
        append_start_diagnostics(
            res.log_path,
            ego=ego,
            alive_sessions=alive_sessions,
            missing_sessions=missing_sessions,
            hints=diag_hints,
            session_tails=session_tails,
        )
        return extract_start_failure(
            "" if used_password else res.stdout,
            res.returncode,
            res.log_path,
            hints=diag_hints,
            missing_sessions=missing_sessions if alive_sessions else None,
            session_errors=session_errors,
        )

    async def check_sessions(self) -> BoardSessionFact:
        checked_at = utc_now()
        try:
            deploy = validate_remote_path(self.robot.deploy_dir)
            session_names = self._validated_sessions()
            target = format_ssh_target(self.robot)
        except ValueError as exc:
            return self._unknown_fact(checked_at, str(exc))

        # Preserve strict errors: `screen -ls` returning rc=1 with "No Sockets found" is the
        # only clean empty-session case; missing screen or SSH errors stay state="unknown".
        remote_script = (
            f"test -d {shlex.quote(deploy)} && "
            "printf '__RP_APP_SCREEN__\\n'; "
            "if ! command -v screen >/dev/null 2>&1; then exit 127; fi; "
            "screen_out=$(screen -ls 2>&1); rc=$?; "
            "printf '%s\\n' \"$screen_out\"; "
            "if [ $rc -eq 1 ] && printf '%s' \"$screen_out\" | grep -q 'No Sockets found'; "
            "then exit 0; else exit $rc; fi"
        )
        try:
            res = await self._run_command(
                build_ssh_argv(self.robot, remote_script),
                timeout_s=self.robot.service_check_timeout_s,
                log_name="board-check",
            )
        except OSError as exc:
            return self._unknown_fact(checked_at, f"无法执行 ssh 命令: {exc}")

        if res.timed_out:
            return self._unknown_fact(checked_at, "SSH 检查超时, 请检查网线与机器人状态", log_path=res.log_path)

        text = res.stdout or ""
        if res.returncode != 0:
            return self._unknown_fact(
                checked_at,
                ssh_failure_message(text, res.returncode, target),
                log_path=res.log_path,
            )

        if "__RP_APP_SCREEN__" not in text:
            return self._unknown_fact(checked_at, "SSH 返回异常, 无法解析 screen 会话状态", log_path=res.log_path)

        screen_text = text.split("__RP_APP_SCREEN__", 1)[1]
        sessions = {
            name: bool(re.search(rf"(?:^|[\s.]){re.escape(name)}(?:\s|$)", screen_text, re.MULTILINE))
            for name in session_names
        }
        state, msg = summarize_board_sessions(sessions)
        return BoardSessionFact(
            ssh_ok=True,
            sessions_known=True,
            sessions=sessions,
            state=state,
            checked_at=checked_at,
            message=msg,
            log_path=res.log_path,
        )

    async def start_services(
        self,
        *,
        ego: bool = True,
        password: str | None = None,
    ) -> tuple[BoardServiceOutcome, BoardSessionFact]:
        if not isinstance(ego, bool):
            raise ValueError("ego 必须是布尔值")
        validated_pw = validate_password(password)

        async with self._op_lock:
            fresh = await self.check_sessions()
            if fresh.ssh_ok is not True or not fresh.sessions_known:
                return (
                    self._start_outcome("failed", f"启动前无法确认机器人 SSH/screen 状态: {fresh.message}", fact=fresh, ego=ego),
                    fresh,
                )
            if any(fresh.sessions.values()):
                alive = [k for k, v in fresh.sessions.items() if v]
                return (
                    self._start_outcome(
                        "failed",
                        f"启动前发现已有板端 screen 会话 ({', '.join(alive)}), 拒绝重复启动; 若需重启请先停止板端服务",
                        fact=fresh,
                        ego=ego,
                    ),
                    fresh,
                )

            deploy = validate_remote_path(self.robot.deploy_dir)
            prefix = build_remote_ros_prefix(self.robot)
            script = f"{prefix} && ./tools/start_rp1_teleop.sh --capture" + (" --ego" if ego else "")

            sudo_responder = (
                InteractiveSudoResponder(validated_pw, format_ssh_target(self.robot))
                if validated_pw is not None
                else None
            )
            start_mono = time.monotonic()
            if sudo_responder is not None:
                res = await self._run_interactive(
                    build_ssh_argv(self.robot, "bash -lc " + shlex.quote("export TERM=xterm; " + script), tty=True),
                    responder=sudo_responder,
                    timeout_s=self.robot.service_start_timeout_s,
                    log_name="board-start",
                )
            else:
                res = await self._run_command(
                    build_ssh_argv(self.robot, "bash -lc " + shlex.quote(script)),
                    timeout_s=self.robot.service_start_timeout_s,
                    log_name="board-start",
                )

            if res.timed_out:
                unknown_fact = self._unknown_fact(
                    utc_now(),
                    "启动命令超时, 远端结果未知; 禁止自动重试, 请重新检查会话与日志",
                    log_path=res.log_path,
                    ssh_ok=fresh.ssh_ok,
                    sessions=fresh.sessions,
                )
                return (
                    self._start_outcome(
                        "unknown",
                        "板端启动命令超时, 远端结果未知; 禁止自动重试, 请点击重新检查或查看日志",
                        fact=fresh,
                        ego=ego,
                        log_path=res.log_path,
                    ),
                    unknown_fact,
                )

            if sudo_responder is not None and sudo_responder.rejected:
                after = await self.check_sessions()
                return (
                    self._start_outcome(
                        "failed",
                        "机器人密码错误, sudo 验证未通过, 推理未启动; 请核对密码并重新检查后再启动",
                        fact=after,
                        ego=ego,
                        log_path=res.log_path,
                    ),
                    after,
                )

            after = await self.check_sessions()
            if res.returncode != 0:
                failure_msg = await self._diagnose_start_failure(
                    res=res,
                    after=after,
                    deploy=deploy,
                    ego=ego,
                    start_mono=start_mono,
                    used_password=validated_pw is not None,
                    diag_hints=sudo_responder.hints if sudo_responder is not None else [],
                )
                return self._start_outcome("failed", failure_msg, fact=after, ego=ego, log_path=res.log_path), after

            if after.ssh_ok is True and after.sessions_known:
                missing = [name for name, alive in after.sessions.items() if not alive]
                if missing:
                    return (
                        self._start_outcome(
                            "failed",
                            f"启动脚本已返回, 但未发现会话: {', '.join(missing)}; 请查看日志后再处理",
                            fact=after,
                            ego=ego,
                            log_path=res.log_path,
                        ),
                        after,
                    )
                return (
                    self._start_outcome(
                        "succeeded",
                        f"板端启动脚本已返回; {len(after.sessions)} 个 screen 会话均在运行 (screen 不代表组件健康, 等待录制状态就绪)",
                        fact=after,
                        ego=ego,
                        log_path=res.log_path,
                    ),
                    after,
                )
            return (
                self._start_outcome(
                    "unknown",
                    "板端启动脚本已返回, 但复核会话失败; 请重新检查",
                    fact=after,
                    ego=ego,
                    log_path=res.log_path,
                ),
                after,
            )

    async def stop_services(
        self,
        *,
        before_stop: Callable[[BoardSessionFact], None],
    ) -> tuple[BoardServiceOutcome, BoardSessionFact]:
        async with self._op_lock:
            fresh = await self.check_sessions()
            if fresh.ssh_ok is not True or not fresh.sessions_known:
                return (
                    self._stop_outcome("failed", f"停止前无法确认机器人 SSH/screen 状态: {fresh.message}", fact=fresh),
                    fresh,
                )
            # No await between the final guard and dispatch of the stop command.
            before_stop(fresh)
            if not any(fresh.sessions.values()):
                return self._stop_outcome("succeeded", "板端当前未运行目标 screen 会话", fact=fresh), fresh

            deploy = validate_remote_path(self.robot.deploy_dir)
            script = f"cd {shlex.quote(deploy)} && ./tools/stop_rp1_teleop.sh"
            res = await self._run_command(
                build_ssh_argv(self.robot, "bash -lc " + shlex.quote(script)),
                timeout_s=self.robot.service_stop_timeout_s,
                log_name="board-stop",
            )
            if res.timed_out:
                unknown_fact = self._unknown_fact(
                    utc_now(),
                    "停止命令超时, 远端结果未知; 禁止自动重试, 请重新检查会话",
                    log_path=res.log_path,
                    ssh_ok=fresh.ssh_ok,
                    sessions=fresh.sessions,
                )
                return (
                    self._stop_outcome(
                        "unknown",
                        "停止板端服务超时, 远端结果未知; 禁止自动重试, 请点击重新检查或查看日志",
                        fact=fresh,
                        log_path=res.log_path,
                    ),
                    unknown_fact,
                )

            after = await self.check_sessions()
            if res.returncode != 0:
                msg = f"板端停止脚本失败 (退出码 {res.returncode})"
                if res.log_path:
                    msg += f"; 日志: {res.log_path}"
                return self._stop_outcome("failed", msg, fact=after, log_path=res.log_path), after

            if after.ssh_ok is True and after.sessions_known:
                alive = [name for name, running in after.sessions.items() if running]
                if alive:
                    return (
                        self._stop_outcome(
                            "failed",
                            f"停止脚本已返回, 但仍有残留会话: {', '.join(alive)}; 请查看板端日志",
                            fact=after,
                            log_path=res.log_path,
                        ),
                        after,
                    )
                return (
                    self._stop_outcome(
                        "succeeded",
                        f"已停止板端服务, {len(after.sessions)} 个目标 screen 会话已全部退出",
                        fact=after,
                        log_path=res.log_path,
                    ),
                    after,
                )
            return (
                self._stop_outcome(
                    "unknown",
                    "停止脚本已返回, 但复核会话失败; 请重新检查",
                    fact=after,
                    log_path=res.log_path,
                ),
                after,
            )
