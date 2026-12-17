// 合成录制 fixture: 覆盖后端文档 §9.2 列出的全部典型状态. 每条记录是"四源事实" (板端 / 本机目录 / 业务库 / 任务),
// 页面看到的阶段, 进度四格, 主按钮等全部由 rules.js / labels.js / actions.js 按这些事实推导, fixture 不直接写结论.
import { makeReport, makeSession, makeSmoothing, makeTransfer, ROBOT_HOST } from "./files.js";
import { bj, mb, sessionIdAt } from "./format.js";

export const BATCHES = {
  b_1214_pm: { id: "b_1214_pm", name: "1214 下午场", task: "pick_cup", trial: false, wearer: "张三", device: "PN-Link", runId: "r_1214_p1", configHash: "9f3c1a7e", state: "open" },
  b_1214_am: { id: "b_1214_am", name: "1214 上午场", task: "pick_cup", trial: false, wearer: "张三", device: "PN-Link", runId: "r_1214_a3", configHash: "9f3c1a7e", state: "closed" },
  trial_093512: { id: "trial_093512", name: "trial_093512", task: "pick_cup", trial: true, wearer: "王五", device: "PN-Link", runId: "r_1214_t1", configHash: "9f3c1a7e", state: "closed" },
  b_1213_pm: { id: "b_1213_pm", name: "1213 下午场", task: "pour_water", trial: false, wearer: "李四", device: "PICO", runId: "r_1213_p2", configHash: "41be07d2", state: "closed" },
  // Migration v3 的导入占位批次: 无记录单录制补记时的锚点批次, 不出现在采集页批次选择中.
  imported: { id: "imported", name: "无记录单 (导入)", task: null, trial: false, wearer: null, device: null, runId: null, configHash: null, state: "closed", imported: true },
};

const W = (en, zh) => ({ en, zh });
export const WARN = {
  rightGap: W("/dexhand_right/cmd: 3 intervals exceed 250 ms freshness threshold (max 412.0 ms)", "右手命令有 3 次间隔超过 250 ms 新鲜度阈值 (最大 412.0 ms)"),
  egoSeq: W("/ego/left/video: 4 sequence numbers missing", "左目视频缺失 4 个设备序号 (丢帧)"),
  imuGap: W("/imu: 2 intervals exceed 100 ms freshness threshold (max 187.5 ms)", "IMU 有 2 次间隔超过 100 ms 新鲜度阈值 (最大 187.5 ms)"),
  metaVer: W("bag/metadata.yaml version 9 is newer than supported; parsed with fallback", "metadata.yaml 版本 9 高于支持版本, 已按兼容方式解析"),
  nonfinite: W("/action: 6 non-finite values in position", "/action 的 position 字段有 6 个非数值"),
};

let seq = 0;
/**
 * 一条录制的四源事实.
 * robot: 板端目录 (status 取自 session.json); raw / incoming / transfer / replay / derived: 本机 recordings/ 各子目录;
 * sheet / qc / archive / events: 业务库 (B10). replayPlan: 离线回放尚未生成时, 生成后的 report 内容.
 */
function rec(o) {
  const startMs = bj(o.start);
  const id = sessionIdAt(startMs, o.hex);
  const session = makeSession({ id, startMs, durS: o.dur, task: o.task, ego: o.ego, status: o.status ?? "saved", error: o.error, missing: o.missing, queueDropped: o.queueDropped, schema: o.schema });
  const bytes = mb(o.mb);
  const closed = session.closed_time_ns;
  const batch = o.batch ? BATCHES[o.batch] : null;
  const report = o.replay || o.replayPlan ? makeReport(session, o.replay || o.replayPlan) : null;
  const fact = {
    id, seq: seq++, startMs, bytes, session,
    robot: o.robot ? { unreadable: !!o.robotUnreadable } : null,
    raw: o.local ? { unreadable: !!o.localUnreadable, parseError: o.localUnreadable ? "session.json: Expecting ',' delimiter: line 41 column 5 (char 1187)" : null } : null,
    incoming: o.incoming != null ? { bytes: Math.round(bytes * o.incoming) } : null,
    transfer: o.transfer ? makeTransfer(session, bytes, { status: o.transfer, startedAt: (closed ?? startMs) + (o.transferAfterMin ?? 6) * 60e3, completedAt: (closed ?? startMs) + ((o.transferAfterMin ?? 6) + 1.5) * 60e3, host: o.transferHost ?? ROBOT_HOST }) : null,
    replay: o.replay ? { ...report, built_at: (closed ?? startMs) + 25 * 60e3 } : null,
    replayFile: o.replay ? { bytes: report.rrd_bytes, sha256: report.rrd_sha256 } : null,
    replayPlan: o.replay ? null : report,
    derived: (o.derived || []).map((d) => ({ id: `${id}_upper_gaussian${d.sigma}ms`, sigma: d.sigma, gap: d.gap, bytes: mb(d.mb), createdAt: closed + d.afterMin * 60e3, report: makeSmoothing(id, { sigma: d.sigma, gap: d.gap }) })),
    sheet: batch ? {
      batchId: batch.id, seq: o.seqInBatch ?? 1, status: o.segment ?? "accepted", runId: batch.runId, configHash: batch.configHash,
      acceptances: o.segment === "deferred" || o.segment === "pending_accept" ? [] : [{ revision: 1, outcome: o.outcome ?? "成功", wearer: batch.wearer, device: batch.device, note: o.note ?? "", at: (closed ?? startMs) + 20e3 }],
      marks: o.marks || [],
    } : null,
    qc: (o.qc || []).map((q, i) => ({ revision: i + 1, conclusion: q.conclusion, reason: q.reason ?? "", ranges: q.ranges ?? [], operator: q.operator ?? "赵质检", at: closed + (q.afterMin ?? 60) * 60e3, l3: {}, acked: q.acked ?? [] })),
    archive: o.archive ? { operator: o.archive.operator ?? "赵质检", location: o.archive.location ?? "", at: closed + o.archive.afterMin * 60e3 } : null,
    // segment_events 中与本录制相关的回传 / 归档 / 清理记录 (时间线第 2, 5 阶段).
    events: o.events ? o.events.map((e) => ({ ...e, at: closed + e.afterMin * 60e3 })) : [],
  };
  return fact;
}

export function initialFacts() {
  seq = 0;
  return [
    // ---------- 1214 下午场 (pick_cup, PN-Link, 张三) ----------
    rec({ start: "2026-12-14 15:33:05", hex: "e7d", dur: 36.8, mb: 590, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 9, robot: true, segment: "pending_accept" }),
    rec({ start: "2026-12-14 15:22:10", hex: "5b19e", dur: 51.0, mb: 410, task: "pick_cup", ego: false, batch: "b_1214_pm", seqInBatch: 8, robot: true, segment: "deferred", marks: [{ elapsed_s: 33.6, tag: "抓取失败" }] }),
    rec({ start: "2026-12-14 15:14:02", hex: "a02c", dur: 38.5, mb: 610, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 7, robot: true, outcome: "成功", note: "" }),
    rec({ start: "2026-12-14 15:09:30", hex: "c4410", dur: 29.8, mb: 470, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 6, robot: true, segment: "redo", outcome: "失败", note: "杯子滑落", marks: [{ elapsed_s: 21.4, tag: "抓取失败" }] }),
    rec({ start: "2026-12-14 14:55:12", hex: "9d2f61", dur: 47.1, mb: 750, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 5, robot: true, incoming: 0.45, transfer: "interrupted", outcome: "成功" }),
    rec({ start: "2026-12-14 14:31:08", hex: "931f78f7", dur: 42.3, mb: 680, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 4, robot: true, local: true, transfer: "complete", outcome: "成功", note: "抓取瞬间右手轻微抖动", marks: [{ elapsed_s: 14.2, tag: "抖动" }], replay: { warnings: [WARN.rightGap], tweaks: { "/dexhand_right/cmd": { gaps: 3, max_interval_ms: 412.0 } } } }),
    rec({ start: "2026-12-14 14:15:22", hex: "3be0", dur: 33.4, mb: 280, task: "pick_cup", ego: false, batch: "b_1214_pm", seqInBatch: 3, robot: true, local: true, transfer: "complete", outcome: "成功", replayPlan: {} }),
    rec({ start: "2026-12-14 14:02:11", hex: "f9a1", dur: 12.1, mb: 95, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 2, robot: true, status: "incomplete", error: "EGO topic /ego/right/video received no messages", missing: ["/ego/right/video"], outcome: "中断", note: "右目相机掉线" }),
    rec({ start: "2026-12-14 13:58:40", hex: "77c2a", dur: 18.0, mb: 260, task: "pick_cup", ego: true, batch: "b_1214_pm", seqInBatch: 1, robot: true, status: "recording", outcome: "中断", note: "录制中板端断电" }),

    // ---------- 1214 上午场 (pick_cup) ----------
    rec({ start: "2026-12-14 11:33:40", hex: "d17", dur: 40.2, mb: 640, task: "pick_cup", ego: true, batch: "b_1214_am", seqInBatch: 4, robot: true, local: true, transfer: "complete", outcome: "成功", replay: { warnings: [] }, qc: [{ conclusion: "rejected", reason: "段头未进入跟随, 曲线前 3 s 缺失", afterMin: 140 }] }),
    rec({ start: "2026-12-14 11:20:35", hex: "4e8a", dur: 44.7, mb: 705, task: "pick_cup", ego: true, batch: "b_1214_am", seqInBatch: 3, robot: true, local: true, transfer: "complete", outcome: "成功", marks: [{ elapsed_s: 13.0, tag: "卡顿" }], replay: { warnings: [WARN.rightGap, WARN.egoSeq], tweaks: { "/dexhand_right/cmd": { gaps: 3, max_interval_ms: 412.0 }, "/ego/left/video": { seq: 4, dropFrames: 4 } } }, qc: [{ conclusion: "conditional", reason: "右手命令短时卡顿, 其余正常", ranges: ["00:12-00:18"], afterMin: 150 }] }),
    rec({ start: "2026-12-14 11:08:58", hex: "c03", dur: 39.6, mb: 620, task: "pick_cup", ego: true, batch: "b_1214_am", seqInBatch: 2, robot: true, local: true, transfer: "complete", outcome: "成功", replay: { warnings: [] }, qc: [{ conclusion: "passed", afterMin: 160 }], derived: [{ sigma: 60, gap: 100, mb: 118, afterMin: 170 }] }),
    rec({ start: "2026-12-14 10:30:15", hex: "ab81", dur: 35.2, mb: 560, task: "pick_cup", ego: true, batch: "b_1214_am", seqInBatch: 1, robot: false, local: true, transfer: "complete", outcome: "成功", replay: { warnings: [] }, qc: [{ conclusion: "passed", afterMin: 90 }], archive: { afterMin: 120, location: "NAS /team/rp1/2026-12-14" }, events: [{ kind: "cleanup", scope: "robot", afterMin: 125, text: "删除板端副本" }] }),

    // ---------- 体验段 ----------
    rec({ start: "2026-12-14 09:35:12", hex: "5e0", dur: 21.6, mb: 330, task: "pick_cup", ego: true, batch: "trial_093512", robot: true, local: true, transfer: "complete", outcome: "成功", note: "体验试采", replay: { warnings: [] }, qc: [{ conclusion: "passed", afterMin: 40 }], archive: { afterMin: 45, location: "" } }),

    // ---------- 1213 下午场 (pour_water, PICO, 李四) ----------
    rec({ start: "2026-12-13 16:22:04", hex: "8a7", dur: 48.3, mb: 380, task: "pour_water", ego: false, batch: "b_1213_pm", seqInBatch: 3, robot: false, local: false, outcome: "成功", qc: [{ conclusion: "passed", afterMin: 50 }], archive: { afterMin: 70, location: "移动硬盘 RP-HDD-03" }, events: [{ kind: "transfer", afterMin: 8, text: "回传完成 · 下载时已校验" }, { kind: "cleanup", scope: "robot", afterMin: 75, text: "删除板端副本" }, { kind: "cleanup", scope: "local", afterMin: 1100, text: "删除本机录制及缓存" }] }),
    rec({ start: "2026-12-13 16:00:11", hex: "2c9d", dur: 52.0, mb: 410, task: "pour_water", ego: false, batch: "b_1213_pm", seqInBatch: 2, robot: false, local: true, transfer: "complete", outcome: "成功", replay: { warnings: [] }, qc: [{ conclusion: "passed", afterMin: 55 }], archive: { afterMin: 80, location: "移动硬盘 RP-HDD-03" }, events: [{ kind: "cleanup", scope: "robot", afterMin: 85, text: "删除板端副本" }] }),
    rec({ start: "2026-12-13 15:45:10", hex: "0e4", dur: 30.0, mb: 240, task: "pour_water", ego: false, batch: "b_1213_pm", seqInBatch: 1, robot: false, local: true, localUnreadable: true, transfer: "complete", outcome: "成功" }),

    // ---------- 无记录单: 命令行 ./record 采集或历史遗留 ----------
    rec({ start: "2026-12-12 20:18:45", hex: "b08", dur: 26.4, mb: 400, task: "wave_hand", ego: true, robot: true }),
    rec({ start: "2026-12-10 18:02:33", hex: "7f3b", dur: 31.7, mb: 250, task: "wave_hand", ego: false, robot: false, local: true, replayPlan: { warnings: [WARN.metaVer] } }),
    rec({ start: "2026-12-05 14:33:00", hex: "6d2e", dur: 28.0, mb: 220, task: "wave_hand", ego: false, robot: false, replay: { warnings: [] } }),
    rec({ start: "2026-11-02 10:15:00", hex: "a1", dur: 60.5, mb: 520, task: "pick_cup", ego: false, schema: 5, robot: false, local: true, transfer: "complete" }),
  ];
}

/** 采集页新录制一段 (演示): 板端写入 status=recording, 实时状态由 B4 探针给出. */
export function newRecordingFact(startMs, { ego, task, batchId, seqInBatch }) {
  const hex = Math.floor(Math.random() * 0xfffffff).toString(16);
  const id = sessionIdAt(startMs, hex);
  const batch = BATCHES[batchId];
  return {
    id, seq: seq++, startMs, bytes: 0,
    session: makeSession({ id, startMs, durS: 0, task, ego, status: "recording" }),
    robot: { unreadable: false }, raw: null, incoming: null, transfer: null, replay: null, replayPlan: null, derived: [],
    sheet: { batchId, seq: seqInBatch, status: "pending_accept", runId: batch.runId, configHash: batch.configHash, acceptances: [], marks: [] },
    qc: [], archive: null, events: [],
  };
}
