import { log } from "./state.js";

// 任务与批次 (design.md §3.4): 任务由云端下发, 带目标段数; 一个任务分多个批次采完.
// 批次在开始本批次时与任务绑定, 之后不可更换. 体验批次不绑定任务, 只录一段, 跳过批次前检查.

// 本批次的有效段数: 已确认 + 稍后补记 (与批次条"已完成"一致).
export const batchDone = (b) => (b ? b.segments.filter((x) => x.status === "accepted" || x.status === "deferred").length : 0);

export const taskById = (state, id) => state.tasks.find((t) => t.id === id) || null;

// 下拉只列没采完的任务.
export const openTasks = (state) => state.tasks.filter((t) => t.done < t.target);

const pad = (n) => String(n).padStart(2, "0");
// 体验批次自动生成的任务名: 会写进录制配置的 task, 用 ASCII.
export const trialTaskName = (d = new Date()) => `trial_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;

// 结束批次时把本批次的有效段数累计到任务上 (正式版由后端按任务汇总).
export function settleBatch(state) {
  const b = state.batch;
  if (!b || b.trial || !b.taskId) return;
  const t = taskById(state, b.taskId);
  if (t) t.done = Math.min(t.target, t.done + batchDone(b));
}

// 磁盘空间检查 (所有批次, 含体验): 进入就绪, 提交开批次和每段保存后各一次.
// 约可再录段数少于 3 段, 或少于本批次还要录的段数时, 在"最近操作"写一条警告.
export function diskCheck(state) {
  const free = Math.min(state.disk.board, state.disk.local);
  const segs = Math.floor(free / state.disk.perSegGb);
  const b = state.batch;
  const left = b && b.target ? Math.max(0, b.target - batchDone(b)) : null;
  const short = left != null && left > 0 && segs < left;
  if (segs >= 3 && !short) return;
  const text = `磁盘空间偏低: 约可再录 ${segs} 段${short ? `, 少于本批次还要录的 ${left} 段` : ""}. 空间不足会导致保存不完整, 建议先去数据页回传并清理.`;
  if (state.log[0]?.text !== text) log(state, "系统", text, "warn");
}
