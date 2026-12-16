"""Batch lifecycle, wearer selection, segment review, and close-batch wizard controller."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
import uuid

from ..config import RESTORE_NOTE
from .models import (
    ConfirmRequiredError,
    PendingReview,
    WorkflowError,
    default_batch_name,
    trial_task_name,
)
from .queries import wizard_step1

if TYPE_CHECKING:
    from .engine import CaptureWorkflowEngine


class BatchController:
    """Owns batch persistence, task/trial binding, segment review, and end-of-batch wizard."""

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    # ── Persistence & recovery helpers ────────────────────────────────────

    def load_or_create_batch(self) -> dict[str, Any]:
        active = self._engine.store.get_active_batch()
        if active is not None:
            return active
        batch = {
            "id": f"b_{uuid.uuid4().hex[:8]}",
            "name": default_batch_name(),
            "task_id": None,
            "task": None,
            "trial": False,
            "device": None,
            "target": None,
            "wearer": self._engine.state.batch.last_wearer,
            "meta": {},
            "state": "draft",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ended_at": None,
            "segments": [],
        }
        self._engine.store.save_batch(batch)
        return batch

    def load_old_batch(self) -> dict[str, Any] | None:
        closed = self._engine.store.get_latest_closed_batch()
        if closed is None:
            return None
        saved = sum(1 for s in closed.get("segments", []) if s.get("result") == "saved")
        if saved <= 0:
            return None
        return {"name": closed["name"], "pending": saved}

    def load_pending_review(self) -> PendingReview | None:
        for segment in self._engine.state.batch.batch.get("segments", []):
            if segment["status"] == "pending_accept":
                marks = self._engine.store.list_segment_marks(segment["session_id"])
                return PendingReview(
                    seq=segment["seq"],
                    trial=segment["trial"],
                    session_id=segment["session_id"],
                    duration_s=segment["duration_s"],
                    result=segment["result"],
                    counts_final=segment["counts_final"],
                    missing_topics=segment["missing_topics"],
                    marks=marks,
                )
        return None

    # ── Batch & wearer commands ───────────────────────────────────────────

    async def cmd_change_wearer(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        batch_st = self._engine.state.batch
        wearer = str(args.get("wearer") or "").strip()
        if not wearer:
            raise WorkflowError("INVALID_WEARER", "穿戴者", "穿戴者名称不能为空.")
        if wearer not in batch_st.wearers:
            batch_st.wearers.append(wearer)
            self._engine.store.set_setting("wearers", batch_st.wearers)
        batch_st.last_wearer = wearer
        self._engine.store.set_setting("last_wearer", wearer)
        batch_st.batch["wearer"] = wearer
        self._engine.store.save_batch(batch_st.batch)
        self._engine.readiness.invalidate("calibrated")
        word = "在头显内校准" if self._engine.teleop.device == "pico" else "标定"
        self._engine.append_log(who, f"更换穿戴者为 {wearer}, 需重新{word}并核对预览", "warn")
        return {"wearer": wearer}

    async def cmd_batch_rename(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        batch = self._engine.state.batch.batch
        name = str(args.get("name") or "").strip()[:40]
        if not name:
            raise WorkflowError("INVALID_NAME", "批次名称", "批次名不能为空.")
        if name != batch["name"]:
            batch["name"] = name
            self._engine.store.save_batch(batch)
            self._engine.append_log(who, f"批次名改为 {name}")
        return {"name": batch["name"]}

    async def cmd_task_select(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        batch = self._engine.state.batch.batch
        task_id = str(args.get("taskId") or args.get("task_id") or "")
        tasks = {t["id"]: t for t in self._engine.store.list_tasks()}
        task = tasks.get(task_id)
        if task is None:
            raise WorkflowError("TASK_NOT_FOUND", "任务", "该任务不存在或已下线.", status_code=404)
        if task["done"] >= task["target"]:
            raise WorkflowError("TASK_COMPLETED", "任务", f"任务 {task['name']} 已采完.", status_code=409)
        if batch.get("task_id") == task_id and not batch.get("trial"):
            return {"task_id": task_id}
        batch["task_id"] = task["id"]
        batch["task"] = task["name"]
        batch["trial"] = False
        batch["target"] = max(1, task["target"] - task["done"])
        self._engine.store.save_batch(batch)
        self._engine.append_log(who, f"为本批次选择任务 {task['name']}")
        return {"task_id": task["id"], "task": task["name"]}

    async def cmd_trial_select(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        batch = self._engine.state.batch.batch
        name = trial_task_name()
        batch["task_id"] = None
        batch["task"] = name
        batch["trial"] = True
        batch["target"] = 1
        self._engine.store.save_batch(batch)
        self._engine.append_log(who, f"体验一段, 不绑定任务 (任务名 {name})")
        return {"task": name, "trial": True}

    async def cmd_trial_cancel(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        batch = self._engine.state.batch.batch
        batch["task_id"] = None
        batch["task"] = None
        batch["trial"] = False
        batch["target"] = None
        self._engine.store.save_batch(batch)
        self._engine.append_log(who, "取消体验, 请在任务栏为本批次选择任务")
        return {"trial": False}

    async def cmd_batch_start(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        batch_st = st.batch
        b = batch_st.batch
        target = b.get("target")
        batch_meta = b["meta"]
        if "target" in args and not b.get("trial"):
            raw = str(args.get("target") or "").strip()
            if raw == "":
                target = None
            elif raw.isdigit():
                val = int(raw)
                target = val if val > 0 else None
            else:
                raise WorkflowError("INVALID_TARGET", "计划段数", "计划段数需为不小于 0 的整数, 留空为不限.")

        meta = args.get("meta")
        if isinstance(meta, dict):
            max_raw = str(meta.get("maxSec", meta.get("max_sec", "")) or "").strip()
            if max_raw and not max_raw.isdigit():
                raise WorkflowError("INVALID_MAX_SEC", "单段上限", "单段上限需为不小于 0 的整数秒, 留空为不限.")
            batch_meta = {
                "instruction": str(meta.get("instruction") or "").strip(),
                "scene": str(meta.get("scene") or "").strip(),
                "hands": meta.get("hands") if meta.get("hands") in ("left", "right", "both") else "both",
                "max_sec": int(max_raw) if max_raw and int(max_raw) > 0 else None,
                "note": str(meta.get("note") or "").strip(),
            }

        device = self._engine.teleop.device
        restart = bool(device and b.get("task") != st.teleop.last_task)
        wearer = str(args.get("wearer") or "").strip()
        what = "体验" if b.get("trial") else "本批次"
        batch_st.applying = "正在应用任务名并重启遥操…" if restart else f"正在开始{what}…"
        self._engine.notify_change()
        try:
            await self._engine.robot.refresh_disk()
            if restart and device == "pico" and st.recording.orphan is None:
                await self._engine.devices.require_pico_service(who)
            if st.recording.orphan is not None and (restart or (wearer and wearer != batch_st.last_wearer)):
                raise ConfirmRequiredError(
                    self._engine.confirm.orphan_prompt(st.recording.orphan, "batch_start", f"开始{what}")
                )
            if restart and device:
                await self._engine.devices.start_teleop(
                    device,
                    task_name=str(b["task"]),
                    publish=self._engine.teleop.facts.publish,
                )
            else:
                st.teleop.last_task = str(b.get("task") or st.teleop.last_task or "teleop")
        except (ConfirmRequiredError, WorkflowError):
            raise
        except Exception as exc:
            self._engine.append_log("系统", f"应用任务名重启遥操失败: {exc}", "error")
            raise WorkflowError(
                "TELEOP_RESTART_FAILED", "遥操服务", f"重启遥操失败: {exc}",
                "批次保持草稿状态, 请检查遥操后重试.", status_code=500,
            ) from exc
        finally:
            batch_st.applying = None
            self._engine.notify_change()

        b.update(state="open", target=target, meta=batch_meta)
        self._engine.capture.evaluate_disk_low()
        self._engine.store.save_batch(b)
        self._engine.append_log(
            who,
            f"开始体验 {b['name']}, 任务 {b['task']} (只录一段)"
            if b.get("trial")
            else f"开始本批次 {b['name']}, 绑定任务 {b['task']}",
            "ok",
        )
        if wearer and wearer != batch_st.last_wearer:
            await self.cmd_change_wearer({"wearer": wearer}, who)
        return {"batch_id": b["id"], "state": b["state"]}

    # ── Segment review commands ───────────────────────────────────────────

    async def cmd_open_review(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        st = self._engine.state
        rv = st.recording.review
        if rv is None:
            raise WorkflowError("NO_REVIEW", "段验收", "没有待验收的段.", status_code=409)
        rv.opened = True
        if rv.trial:
            self._engine.append_log("系统", "首段试采: 建议先去数据页回传并回放首段, 确认质检无误再继续正式采集")
        if st.teleop.phase == "restoring":
            self._engine.append_log("系统", "机器人正在复原中, 请等待目标回到站姿")
        elif st.teleop.phase in ("following", "hold"):
            self._engine.append_log(
                "系统",
                f"机器人仍在跟随, 建议复原 (可按 X 或在右上角「更多」菜单复原). {RESTORE_NOTE}",
                "warn",
            )
        return {"session_id": rv.session_id}

    async def cmd_accept(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("accept", "accepted", args, who)

    async def cmd_defer(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("defer", "deferred", args, who)

    async def cmd_redo(self, args: dict[str, Any], who: str) -> dict[str, Any]:
        return await self._finish_review("redo", "redo", args, who)

    async def _finish_review(self, cmd: str, status: str, args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        rec = st.recording
        batch_st = st.batch
        assert rec.review is not None
        completion = args.get("completion")
        if cmd == "accept" and completion not in ("成功", "失败", "中断"):
            raise WorkflowError("COMPLETION_REQUIRED", "段验收", "请先选择任务完成情况.", "选择成功, 失败或中断后再确认.")

        with self._engine.pending_command(cmd):
            r = rec.review
            tags = [str(t) for t in (args.get("tags") or [])]
            note = str(args.get("note") or "").strip()
            # "Decide later" keeps every field mark for the data page; accept / redo keep the selected tags only.
            kept_marks = list(r.marks) if cmd == "defer" else [m for m in r.marks if m["tag"] in tags] if tags else []
            self._engine.store.save_segment({
                "session_id": r.session_id,
                "batch_id": batch_st.batch["id"],
                "run_id": self._engine.teleop.run_id,
                "seq": r.seq,
                "trial": r.trial,
                "origin": "page",
                "result": r.result,
                "counts_final": r.counts_final,
                "missing_topics": r.missing_topics,
                "duration_s": r.duration_s,
                "status": status,
            })
            self._engine.store.replace_segment_marks(r.session_id, kept_marks)
            rev_no = self._engine.store.append_acceptance(
                r.session_id,
                outcome=completion,
                wearer=batch_st.last_wearer,
                tags=tags,
                notes=note,
            )
            self._engine.store.append_segment_event(
                r.session_id, f"review_{status}", {"revision": rev_no, "completion": completion}
            )
            batch_st.batch["segments"] = self._engine.store.list_batch_segments(batch_st.batch["id"])
            rec.review = self.load_pending_review()

            msg_map = {
                "accept": (f"确认第 {r.seq} 段", "ok"),
                "defer": (f"第 {r.seq} 段稍后补记", "info"),
                "redo": (f"第 {r.seq} 段标记需重采", "warn"),
            }
            text, level = msg_map[cmd]
            self._engine.append_log(who, text, level)

            if batch_st.batch.get("trial") and rec.review is None:
                self._open_wizard()
            return {"session_id": r.session_id, "status": status, "revision": rev_no}

    # ── Close-batch wizard commands ───────────────────────────────────────

    def _open_wizard(self) -> None:
        batch_st = self._engine.state.batch
        if batch_st.wizard is None:
            batch_st.wizard = {"robot_supported": False, "exited": False, "board_closed": False}
            self._engine.store.save_wizard(batch_st.batch["id"], batch_st.wizard)

    async def cmd_wizard_open(self, _args: dict[str, Any], _who: str) -> dict[str, Any]:
        self._open_wizard()
        return {"opened": True}

    async def cmd_wizard_set(self, args: dict[str, Any], _who: str) -> dict[str, Any]:
        batch_st = self._engine.state.batch
        if batch_st.wizard is None:
            raise WorkflowError("NO_WIZARD", "结束批次向导", "向导未打开.", status_code=409)
        field = str(args.get("field") or "")
        value = bool(args.get("value"))
        if field in ("robotSupported", "robot_supported"):
            if not wizard_step1(self._engine)[0]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "请先完成第 1 步录制核对.", status_code=409)
            if batch_st.wizard["exited"]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "已退出遥操, 不可取消第 2 步确认.", status_code=409)
            batch_st.wizard["robot_supported"] = value
        elif field in ("boardClosed", "board_closed"):
            if not batch_st.wizard["exited"]:
                raise WorkflowError("WIZARD_STEP_LOCKED", "结束批次向导", "请先在第 3 步退出遥操.", status_code=409)
            batch_st.wizard["board_closed"] = value
        else:
            raise WorkflowError("INVALID_FIELD", "结束批次向导", f"不支持的向导字段: {field}")
        self._engine.store.save_wizard(batch_st.batch["id"], batch_st.wizard)
        return dict(batch_st.wizard)

    async def cmd_exit_teleop(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        batch_st = st.batch
        if batch_st.wizard is None:
            raise WorkflowError("NO_WIZARD", "退出遥操", "请在结束批次向导中退出遥操.", status_code=409)
        if not wizard_step1(self._engine)[0] or not batch_st.wizard["robot_supported"]:
            raise WorkflowError("WIZARD_STEP_LOCKED", "退出遥操", "请先完成前置核对并确认机器人已支撑失能.", status_code=409)
        is_recording_like = st.recording.is_recording_like(
            teleop_status=self._engine.teleop.status,
            teleop_run_id=self._engine.teleop.run_id,
        )
        if is_recording_like or st.recording.fact.state in ("starting", "saving"):
            raise WorkflowError(
                "RECORDING_ACTIVE", "退出遥操", "录制期间不可退出遥操, 退出遥操不会停止板端录制.",
                "请先停止并保存.", status_code=409,
            )
        with self._engine.pending_command("exit_teleop"):
            await self._engine.teleop.stop(recording_active=False)
            st.teleop.phase = "standby"
            batch_st.wizard["exited"] = True
            self._engine.store.save_wizard(batch_st.batch["id"], batch_st.wizard)
            self._engine.append_log(who, "退出遥操", "ok")
        return {"exited": True}

    async def cmd_wizard_close(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        st = self._engine.state
        batch_st = st.batch
        if batch_st.wizard is None:
            return {"finished": False}
        finished = bool(batch_st.wizard.get("exited"))
        old_id = batch_st.batch["id"]
        if finished:
            batch_st.batch["state"] = "closed"
            batch_st.batch["ended_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._engine.store.save_batch(batch_st.batch)
            self._engine.store.save_wizard(old_id, None)
            self._engine.append_log(
                who,
                f"结束体验 {batch_st.batch['name']}" if batch_st.batch.get("trial") else f"结束批次 {batch_st.batch['name']}",
                "ok",
            )
            saved = sum(1 for s in batch_st.batch.get("segments", []) if s.get("result") == "saved")
            if saved > 0:
                batch_st.old_batch = {"name": batch_st.batch["name"], "pending": saved}
            self._engine.readiness.invalidate("robotReady", "calibrated")
            self._engine.teleop.device = None
            st.teleop.last_task = None
            batch_st.wizard = None
            batch_st.batch = self.load_or_create_batch()
        else:
            self._engine.store.save_wizard(old_id, None)
            batch_st.wizard = None
        return {"finished": finished}
