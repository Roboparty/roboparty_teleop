"""Batch lifecycle, wearer selection, segment review, and close-batch wizard controller."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
import uuid

from ..config import RESTORE_NOTE
from ..store.sqlite import utc_now_iso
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

# Batch metadata a task may prescribe (read-only in the precheck while bound to the task).
TASK_META_KEYS = ("instruction", "scene", "hands", "max_sec")


class BatchController:
    """Owns batch persistence, task/trial binding, segment review, and end-of-batch wizard."""

    def __init__(self, engine: CaptureWorkflowEngine) -> None:
        self._engine = engine

    # ── Persistence & recovery helpers ────────────────────────────────────

    def load_or_create_batch(self, *, fresh: bool = False) -> dict[str, Any]:
        """Resume the active batch, or start a new draft. `fresh` skips the lookup right after a close,
        whose write may still sit in the degraded-write buffer."""
        active = None if fresh else self._engine.store.get_active_batch()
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
        source = " (来自任务页)" if args.get("from") == "tasks" else ""
        if batch.get("task_id") == task_id and not batch.get("trial"):
            return {"task_id": task_id}
        info = self._engine.tasks.check_selectable(task_id)
        replaced = (
            "取消体验" if batch.get("trial")
            else f"替换原任务 {batch['task']}" if batch.get("task_id") and batch.get("task")
            else ""
        )
        meta = dict(batch.get("meta") or {})
        meta["target_is_default"] = True
        batch["meta"] = meta
        batch["trial"] = False
        self.apply_task_to_draft(info)
        self._engine.store.save_batch(batch)
        self._engine.append_log(
            who, f"为本批次选择任务 {info['title']}{source}" + (f", {replaced}" if replaced else ""), "ok" if source else "info",
        )
        return {"task_id": info["id"], "task": info["code"]}

    # ── Task binding helpers (backend/docs/tasks.md §5.2, §8.1) ───────────

    def apply_task_to_draft(self, info: dict[str, Any]) -> bool:
        """Bind / refresh the draft to the task's latest definition. Returns True when anything changed."""
        b = self._engine.state.batch.batch
        meta = dict(b.get("meta") or {})
        before = (b.get("task_id"), b.get("task"), b.get("target"), dict(meta))
        values, locked = self._engine.tasks.requirements_meta(info)
        defaults = {"instruction": "", "scene": "", "hands": "both", "max_sec": None}
        for key in TASK_META_KEYS:
            if key in values:
                meta[key] = values[key]
            elif key in (meta.get("meta_locked") or []):
                meta[key] = defaults[key]  # requirement withdrawn: unlock and clear the old value
        meta["meta_locked"] = locked
        meta["task_revision"] = info["revision"]
        meta["task_title"] = info["title"]
        meta["task_device"] = (info.get("requirements") or {}).get("device")
        if meta.get("target_is_default", True):
            meta["target_is_default"] = True
            b["target"] = max(1, info["remaining_settled"])
        b["task_id"] = info["id"]
        b["task"] = info["code"]
        b["meta"] = meta
        return before != (b.get("task_id"), b.get("task"), b.get("target"), meta)

    def unbind_task(self, reason: str) -> None:
        """Drop a draft's task binding and everything the task prescribed; keep operator-entered fields."""
        b = self._engine.state.batch.batch
        meta = dict(b.get("meta") or {})
        for key in meta.pop("meta_locked", []) or []:
            meta.pop(key, None)
        for key in ("task_revision", "task_title", "task_device", "target_is_default"):
            meta.pop(key, None)
        b.update(task_id=None, task=None, trial=False, target=None, meta=meta)
        self._engine.store.save_batch(b)
        self._engine.append_log("系统", reason, "warn")

    def reconcile_bound_task(self) -> None:
        """React to a mirror change of the bound task (§5.2): refresh / unbind drafts, log for started batches."""
        b = self._engine.state.batch.batch
        if not b or b.get("trial") or not b.get("task_id"):
            return
        tasks = self._engine.tasks
        info = tasks.task_info(b["task_id"])
        title = (info or {}).get("title") or (b.get("meta") or {}).get("task_title") or b.get("task") or "该任务"
        if b["state"] == "draft":
            problem = tasks.selection_problem(b["task_id"])
            if problem is not None:
                if info is None or not info["assigned"]:
                    what = "已撤回"
                else:
                    what = {"TASK_PAUSED": "已暂停", "TASK_CANCELLED": "已取消", "TASK_COMPLETED": "已采完"}.get(problem[0], "不可选")
                self.unbind_task(f"任务 {title} {what}, 已从草稿批次移除. 请重新选择任务.")
                self._engine.readiness.invalidate("previewOk")
                return
            old_code = b.get("task")
            old_rev = (b.get("meta") or {}).get("task_revision")
            assert info is not None
            if self.apply_task_to_draft(info):
                self._engine.store.save_batch(b)
                if old_rev != info["revision"]:
                    code_note = f", 录制代号 {old_code} → {info['code']}" if old_code != info["code"] else ""
                    self._engine.append_log("系统", f"任务 {title} 的要求已更新{code_note}, 草稿批次已按最新要求预填.")
            return
        meta = b.get("meta") or {}
        seen = meta.get("task_revision_seen", meta.get("task_revision"))
        if info is None:
            return
        if info["revision"] != seen:
            meta["task_revision_seen"] = info["revision"]
            self._engine.store.save_batch(b)
            if info["status"] in ("paused", "cancelled") or not info["assigned"]:
                self._engine.append_log(
                    "系统", f"任务 {title} 已在任务平台{info['status_label'][1:] if info['assigned'] else '撤回'}. 本批次可以采完, 之后不能再选这个任务.", "warn",
                )
            else:
                self._engine.append_log("系统", f"任务 {title} 的要求已更新, 本批次继续按开始时的要求采集.", "warn")

    async def cmd_trial_select(self, _args: dict[str, Any], who: str) -> dict[str, Any]:
        batch = self._engine.state.batch.batch
        name = trial_task_name()
        meta = dict(batch.get("meta") or {})
        for key in meta.pop("meta_locked", []) or []:
            meta.pop(key, None)
        for key in ("task_revision", "task_title", "task_device", "target_is_default"):
            meta.pop(key, None)
        batch["meta"] = meta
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
        task_rev: int | None = None
        task_info: dict[str, Any] | None = None
        if b.get("task_id") and not b.get("trial"):
            # Final check inside the orchestration step (§5.2 #3): ownership, status, remaining, latest draft.
            task_info = self._engine.tasks.check_selectable(b["task_id"])
            if self.apply_task_to_draft(task_info):
                self._engine.store.save_batch(b)
            blocked = self._engine.tasks.device_block(task_info, self._engine.teleop.device)
            if blocked:
                raise WorkflowError("TASK_DEVICE_MISMATCH", "输入设备", blocked, status_code=409)
            task_rev = task_info["revision"]
        target = b.get("target")
        batch_meta = dict(b["meta"])
        target_is_default = batch_meta.get("target_is_default", False)
        if "target" in args and not b.get("trial"):
            raw = str(args.get("target") or "").strip()
            if raw == "":
                target = None
            elif raw.isdigit():
                val = int(raw)
                target = val if val > 0 else None
            else:
                raise WorkflowError("INVALID_TARGET", "计划段数", "计划段数需为不小于 0 的整数, 留空为不限.")
            if target != b.get("target"):
                target_is_default = False

        meta = args.get("meta")
        if isinstance(meta, dict):
            max_raw = str(meta.get("maxSec", meta.get("max_sec", "")) or "").strip()
            if max_raw and not max_raw.isdigit():
                raise WorkflowError("INVALID_MAX_SEC", "单段上限", "单段上限需为不小于 0 的整数秒, 留空为不限.")
            batch_meta.update({
                "instruction": str(meta.get("instruction") or "").strip(),
                "scene": str(meta.get("scene") or "").strip(),
                "hands": meta.get("hands") if meta.get("hands") in ("left", "right", "both") else "both",
                "max_sec": int(max_raw) if max_raw and int(max_raw) > 0 else None,
                "note": str(meta.get("note") or "").strip(),
            })
        # Fields the task prescribes are read-only: the task's value always wins over the form.
        for key in batch_meta.get("meta_locked") or []:
            batch_meta[key] = b["meta"].get(key)
        if task_info is not None:
            batch_meta["target_is_default"] = target_is_default
            batch_meta["task_requirements"] = dict(task_info.get("requirements") or {})
            batch_meta["task_revision_seen"] = task_rev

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

        if task_rev is not None:
            latest = self._engine.tasks.task_info(b.get("task_id"))
            if (
                latest is None
                or latest["revision"] != task_rev
                or (b.get("meta") or {}).get("task_revision") != task_rev
                or self._engine.tasks.selection_problem(b.get("task_id")) is not None
            ):
                raise WorkflowError(
                    "TASK_CHANGED", "任务", "任务要求已更新, 请重新检查后开始本批次.",
                    "批次保持草稿状态.", status_code=409,
                )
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
            st.teleop.restore_required = st.teleop.phase != "standby"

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
            closed = {**batch_st.batch, "state": "closed", "ended_at": utc_now_iso()}
            report = self._engine.tasks.prepare_batch_report(closed)
            status = self._engine.store.close_batch_with_report(closed, report)
            if status == "rejected":
                raise WorkflowError(
                    "DB_WRITE_FAILED", "本机数据库", "批次结束未能写入本机数据库 (写缓冲已满).",
                    "批次与向导保持原状, 请检查磁盘后重试.", status_code=503,
                )
            batch_st.batch = closed
            self._engine.tasks.on_batch_closed(status)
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
            batch_st.batch = self.load_or_create_batch(fresh=True)
        else:
            self._engine.store.save_wizard(old_id, None)
            batch_st.wizard = None
        return {"finished": finished}
