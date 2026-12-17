// B7 详情组装 (后端文档 §4.4): RecordingDetailView. 每个阶段只从权威来源读取:
// 采集 ← 业务库 + session.json; 回传 ← transfers/<id>.json; 质检 ← qc_records + report.json; 后处理 ← processed/; 归档与清理 ← archive_marks + segment_events.
import { SCOPES } from "./cleanup.js";
import { LOCAL_ROOT, REMOTE_ROOT, isEgoTopic } from "./files.js";
import { fmtBytes, fmtDateTime, fmtElapsed, fmtPrecise, fmtShort } from "./format.js";
import { qcText } from "./labels.js";
import { captureOutcome, facts, isPendingDeferred } from "./rules.js";
import { summarize } from "./summary.js";

const scopeText = (scope) => SCOPES[scope].brief || SCOPES[scope].label;

function timeline(x, row) {
  const f = x.f;
  const acc = x.acc;
  const transferEvent = f.events.find((e) => e.kind === "transfer");
  const cleanups = f.events.filter((e) => e.kind === "cleanup");

  // 1. 采集: 人 = 穿戴者 (acceptances 无操作人字段, 系统无账号体系).
  const capture = {
    key: "capture", title: "采集",
    state: x.inProgress ? "current" : x.unreadable || ["incomplete", "unfinalized"].includes(x.eff) ? "error" : "done",
    time: fmtShort(f.startMs), person: row.wearer ? `穿戴者 ${row.wearer}` : "穿戴者 —",
    summary: x.inProgress ? row.stage_pill.text : `${row.capture_outcome}${row.mark_count ? ` · 异常标记 ${row.mark_count}` : ""}`,
    history: [
      { at: f.startMs, text: `开始录制${x.batch ? ` · ${x.batch.name} 第 ${x.sheet.seq} 段` : ""}` },
      ...(f.session.closed_time_ns ? [{ at: f.session.closed_time_ns, text: `录制收尾 · ${f.session.status}` }] : []),
      ...(x.sheet?.acceptances || []).map((a) => ({ at: a.at, text: `记录单第 ${a.revision} 版 · 采集结论 ${a.outcome} · 穿戴者 ${a.wearer}${a.note ? ` · 备注: ${a.note}` : ""}` })),
    ],
  };

  // 2. 回传
  const job = x.transferJob?.item;
  const transfer = {
    key: "transfer", title: "回传", person: "",
    state: x.localState === "present" ? "done" : job || x.partial ? "current" : transferEvent ? "done" : "pending",
    time: f.transfer?.completed_at ? fmtShort(f.transfer.completed_at) : transferEvent ? fmtShort(transferEvent.at) : "",
    summary: x.localState === "present" ? (x.localVerified ? "下载时已校验" : "本机存在 · 未经系统回传校验")
      : job ? job.stageText : x.partial ? (x.eff === "saved" ? "回传中断 · 可续传" : "未完成下载") : transferEvent ? "已回传 · 本机已清理"
        : ["incomplete", "unfinalized"].includes(x.eff) ? "不可回传" : "待回传",
    history: [
      ...(f.transfer ? [{ at: f.transfer.started_at, text: `开始回传 · 来源 ${f.transfer.host}` }] : []),
      ...(f.transfer?.completed_at ? [{ at: f.transfer.completed_at, text: `回传完成 · ${f.transfer.source.files.length} 个文件下载时已校验` }] : []),
      ...(f.transfer && f.transfer.status !== "complete" ? [{ at: f.transfer.started_at, text: `回传${f.transfer.status === "failed" ? "失败" : "中断"} · 本机暂存保留, 可续传` }] : []),
      ...(transferEvent ? [{ at: transferEvent.at, text: transferEvent.text }] : []),
    ],
  };

  // 3. 质检: 人 = 提交时填写的质检人.
  const q = x.qcLatest;
  const qc = {
    key: "qc", title: "质检",
    state: q ? (q.conclusion === "rejected" ? "error" : "done") : x.localState === "present" && !x.legacy ? "current" : "pending",
    time: q ? fmtShort(q.at) : "", person: q ? `质检人 ${q.operator}` : "",
    summary: q ? qcText(q.conclusion) : x.legacy ? "旧格式不适用" : x.localState === "present" ? "待质检" : "未开始",
    history: f.qc.map((r) => ({ at: r.at, text: `第 ${r.revision} 次质检 · ${qcText(r.conclusion)} · 质检人 ${r.operator}${r.ranges.length ? ` · 时间段 ${r.ranges.join(", ")}` : ""}${r.reason ? ` · 原因: ${r.reason}` : ""}` })),
  };

  // 4. 后处理 (可选)
  const smoothing = x.active?.job.kind === "smooth" ? x.active : null;
  const post = {
    key: "post", title: "后处理", person: "",
    state: smoothing ? "current" : f.derived.length ? "done" : "pending", optional: true,
    time: f.derived.length ? fmtShort(f.derived[f.derived.length - 1].createdAt) : "",
    summary: smoothing ? smoothing.item.stageText : f.derived.length ? f.derived.map((d) => `平滑 ${d.sigma}ms`).join(" · ") : "未生成 (可选)",
    history: f.derived.map((d) => ({ at: d.createdAt, text: `生成派生 ${d.id} · sigma ${d.sigma} ms, gap ${d.gap} ms` })),
  };

  // 5. 归档 / 清理
  const a = f.archive;
  const arch = {
    key: "archive", title: "归档 / 清理",
    state: a ? "done" : "pending", time: a ? fmtShort(a.at) : "", person: a ? `归档人 ${a.operator}` : "",
    summary: a ? `已归档${a.location ? ` · ${a.location}` : ""}${cleanups.length ? ` · ${cleanups.map((c) => scopeText(c.scope)).join(", ")}` : ""}` : cleanups.length ? cleanups.map((c) => scopeText(c.scope)).join(", ") : "未归档",
    history: [
      ...(a ? [{ at: a.at, text: `标记已归档 · 归档人 ${a.operator}${a.location ? ` · 存放位置: ${a.location}` : ""} (系统仅记录, 未拷贝文件)` }] : []),
      ...cleanups.map((c) => ({ at: c.at, text: c.text })),
    ].sort((m, n) => m.at - n.at),
  };
  const stages = [capture, transfer, qc, post, arch];
  for (const s of stages) s.history = s.history.map((h) => ({ ...h, time: fmtDateTime(h.at) }));
  return stages;
}

function forensic(x) {
  const robotPath = `${REMOTE_ROOT}/${x.f.id}`;
  if (x.eff === "incomplete") {
    return {
      kind: "incomplete", title: "保存不完整 (incomplete)", error: x.f.session.error, missing: x.f.session.missing_topics, queueDropped: x.f.session.queue_dropped,
      note: "该录制收尾时被录制器判为不完整, 仅已保存 (saved) 的录制可回传.",
      steps: [
        `保留板端目录 ${robotPath}, 不要在板端直接移动或改名.`,
        "在板端查看采集日志 (录制器 capture_recorder 输出) 中该时刻前后的报错, 定位缺失话题的来源设备.",
        "如需留档, 另行复制到 recordings/raw/ 之外的目录 (例如 ~/forensics/), 不要放回 raw/.",
        "取证完成或确认废弃后, 可从\"清理…\"删除板端副本 (确认页须勾选\"已取证或确认废弃\").",
      ],
    };
  }
  if (x.eff === "unfinalized") {
    const location = x.f.robot ? "板端" : "本机";
    const recordingPath = x.f.robot ? robotPath : `${LOCAL_ROOT}/raw/${x.f.id}`;
    return {
      kind: "unfinalized", title: "未正常收尾", error: x.f.session.error, missing: [], queueDropped: x.f.session.queue_dropped,
      note: "session.json 停留在录制中 (status=recording, closed_time_ns 为空), 当前并未在录这一段: 录制进程曾被强杀或断电, 数据可能缺少文件尾. 系统不提供删除.",
      steps: [
        `保留${location}目录 ${recordingPath}.`,
        `在${location}查看采集日志与系统日志, 确认中断时刻与原因 (断电, 进程被结束等).`,
        "如需留档, 另行复制到 recordings/raw/ 之外的目录; MCAP 缺少文件尾时需用 mcap 工具恢复后再分析.",
        `处理完毕后由管理员在${location}人工删除该目录, 刷新列表即可消失.`,
      ],
    };
  }
  if (x.unreadable) {
    return {
      kind: "corrupted", title: "元数据损坏", error: x.f.raw?.parseError || "session.json 无法读取", missing: [], queueDropped: null,
      note: "session.json 无法解析, 系统无法判断录制是否已结束, 因此禁止回传与清理.",
      steps: [
        `在本机路径 ${LOCAL_ROOT}/raw/${x.f.id}/ 中人工检查 session.json 与 bag/ 内容.`,
        "如板端仍保留该录制, 可与板端副本比对; 确认废弃后由管理员人工删除.",
      ],
    };
  }
  return null;
}

function machine(x) {
  const s = x.session;
  if (!s) return null;
  const closed = s.closed_time_ns;
  return {
    schema_version: s.schema_version,
    started_at: fmtPrecise(s.start_time_ns), closed_at: fmtPrecise(closed),
    start_time_ns: `${s.start_time_ns}000000`, closed_time_ns: closed ? `${closed}000000` : null,
    duration_s: closed ? (closed - s.start_time_ns) / 1000 : null,
    total_bytes: x.f.bytes,
    ego_enabled: s.ego_enabled, ego: s.ego || null,
    queue_dropped: s.queue_dropped,
    counts_final: closed != null,
    status: s.status, error: s.error,
    missing_topics: s.missing_topics,
    expected: s.topics.length,
    topic_counts: s.topics.map((t) => ({ topic: t, count: s.message_counts[t], missing: s.missing_topics.includes(t), ego: isEgoTopic(t) })),
    timezone: s.timezone, timestamp_source: s.timestamp_source,
  };
}

function transferInfo(f) {
  const t = f.transfer;
  if (!t) return null;
  return {
    status: t.status,
    status_text: { complete: "下载时已校验", interrupted: "回传中断", failed: "回传失败", transferring: "传输中" }[t.status],
    source_host: t.host, remote_root: t.remote_root,
    completed_at: fmtDateTime(t.completed_at), file_count: t.source.files.length,
    files: t.source.files.map((x) => ({ path: x.path, bytes: fmtBytes(x.bytes), sha256: x.sha256 })),
  };
}

function replaySummary(x) {
  const f = x.f;
  const building = x.active?.job.kind === "replay_build" ? x.active.item : null;
  if (!x.replayValid) return { status: building ? "building" : f.replay ? "stale" : "none", status_text: building ? building.stageText : x.legacy ? "旧格式不支持回放" : f.replay ? "缓存已失效，打开回放时重建" : "未生成", warnings: [], brief: [] };
  const topics = Object.entries(f.replay.topics);
  return {
    status: "complete", status_text: "已生成", built_at: fmtDateTime(f.replay.built_at), rrd_bytes: fmtBytes(f.replay.rrd_bytes),
    warnings: f.replay.warnings,
    brief: topics.map(([t, v]) => ({ topic: t, hz: v.rate_hz, max_gap: v.max_interval_ms })),
  };
}

function sheetInfo(x) {
  const s = x.sheet;
  const deferred = isPendingDeferred(x);
  const blocked = s?.status === "pending_accept" ? "该段正在采集页验收, 请在采集页完成" : x.inProgress ? "录制尚未结束" : x.unreadable ? "元数据损坏" : null;
  return {
    has_sheet: !!s,
    batch: x.batch?.name ?? null, task: x.batch?.task || x.session?.task || x.f.session.task, trial: !!x.batch?.trial,
    wearer: x.acc?.wearer || x.batch?.wearer || null, device: x.batch?.device || null,
    run_id: s?.runId ?? null, config_hash: s?.configHash ?? null,
    outcome: captureOutcome(x), note: x.acc?.note || "",
    field_redo: s?.status === "redo",
    marks: (s?.marks || []).map((m) => ({ ...m, at: fmtElapsed(m.elapsed_s) })),
    revisions: (s?.acceptances || []).map((a) => ({ ...a, time: fmtDateTime(a.at) })).reverse(),
    mode: blocked ? null : deferred ? "fill" : "revise",
    blocked_reason: blocked,
    defaults: { outcome: x.acc?.outcome || "成功", wearer: x.acc?.wearer || x.batch?.wearer || "", note: x.acc?.note || "" },
  };
}

function paths(x) {
  const f = x.f;
  const out = [];
  if (f.robot) out.push({ key: "robot", label: "板端", path: `${REMOTE_ROOT}/${f.id}`, bytes: fmtBytes(f.bytes) });
  if (f.raw) out.push({ key: "raw", label: "本机 raw/", path: `${LOCAL_ROOT}/raw/${f.id}`, bytes: fmtBytes(f.bytes) });
  if (f.incoming) out.push({ key: "incoming", label: "本机暂存", path: `${LOCAL_ROOT}/.incoming/${f.id}`, bytes: fmtBytes(f.incoming.bytes) });
  if (f.replay) out.push({ key: "replay", label: "回放缓存", path: `${LOCAL_ROOT}/replay/${f.id}`, bytes: fmtBytes(f.replay.rrd_bytes) });
  if (f.transfer) out.push({ key: "transfer", label: "传输记录", path: `${LOCAL_ROOT}/transfers/${f.id}.json`, bytes: "4 KB" });
  for (const d of f.derived) out.push({ key: `derived-${d.id}`, label: "派生", path: `${LOCAL_ROOT}/processed/${d.id}`, bytes: fmtBytes(d.bytes) });
  return out;
}

export function detailView(f, ctx) {
  const x = facts(f, ctx);
  const row = summarize(f, ctx);
  return {
    ...row,
    timeline: timeline(x, row),
    forensic: forensic(x),
    machine: machine(x),
    machine_missing_reason: x.session ? null : x.unreadable ? "session.json 无法解析" : x.cacheOnly ? "无原始数据, 仅有回放缓存" : "本机与板端均无副本, 机器元数据不可读",
    transfer_info: transferInfo(f),
    replay_summary: replaySummary(x),
    sheet: sheetInfo(x),
    derived_details: f.derived.map((d) => ({ id: d.id, sigma_ms: d.sigma, gap_ms: d.gap, bytes: fmtBytes(d.bytes), created_at: fmtDateTime(d.createdAt), joints: d.report.joints, path: `${LOCAL_ROOT}/processed/${d.id}` })),
    paths: paths(x),
    started_text: fmtDateTime(f.startMs),
  };
}
