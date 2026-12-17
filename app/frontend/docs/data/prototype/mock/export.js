// B10 记录单 CSV 导出 (后端文档 §7.2): UTF-8 带 BOM, 列与 Part III 3.3.2 记录单一致.
import { fmtDateTime, fmtElapsed } from "./format.js";
import { qcText } from "./labels.js";
import { captureOutcome, facts } from "./rules.js";

const COLUMNS = ["批次名", "任务名", "录制编号", "穿戴者", "输入设备", "开始时间", "结束时间", "时长(s)", "录制结果", "是否已收尾", "缺失话题", "队列丢弃", "采集结论", "现场备注", "异常标记", "质检结论", "质检原因/时间段", "质检人", "归档状态", "留存位置", "归档人"];

const cell = (v) => {
  const s = String(v ?? "");
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export function sheetCsv(state, ctx, ids) {
  const lines = [COLUMNS.join(",")];
  for (const id of ids) {
    const f = state.facts.find((r) => r.id === id);
    const x = facts(f, ctx);
    const s = x.session;
    const q = x.qcLatest;
    lines.push([
      x.batch?.name ?? "", x.batch?.task || s?.task || f.session.task, f.id, x.acc?.wearer || x.batch?.wearer || "", x.batch?.device || "",
      fmtDateTime(f.startMs), s?.closed_time_ns ? fmtDateTime(s.closed_time_ns) : "", s?.closed_time_ns ? ((s.closed_time_ns - s.start_time_ns) / 1000).toFixed(1) : "",
      s?.status ?? (x.unreadable ? "unreadable" : ""), s ? (s.closed_time_ns != null ? "是" : "否") : "", s?.missing_topics.join(" ") ?? "", s?.queue_dropped ?? "",
      captureOutcome(x), x.acc?.note || "", (x.sheet?.marks || []).map((m) => `${fmtElapsed(m.elapsed_s)} ${m.tag}`).join("; "),
      q ? qcText(q.conclusion) : "", q ? [q.ranges.join(" "), q.reason].filter(Boolean).join(" / ") : "", q?.operator || "",
      f.archive ? "已归档" : "未归档", f.archive?.location || "", f.archive?.operator || "",
    ].map(cell).join(","));
  }
  return `\uFEFF${lines.join("\r\n")}\r\n`;
}
