// B8 质检服务 (后端文档 §6): L1–L4 清单, 建议结论与提交强校验.
// L2 只给数值与报告告警, 不给合格 / 不合格阈值判定; 报告告警无时刻, 不提供定位 (只有 L4 现场异常标记可定位).
import { isEgoTopic } from "./files.js";
import { fakeSha, fmtDateTime, fmtElapsed } from "./format.js";
import { redoAction } from "./actions.js";
import { QC_CONCLUSIONS, qcText, qcTone } from "./labels.js";
import { captureOutcome, facts, legacyReason } from "./rules.js";

/** 告警 key = "<序号>-<sha256(文本)[:8]>", 并绑定当前 report 的 rrd_sha256 (缓存重建后旧确认失效). */
export const warningKey = (i, en) => `${i + 1}-${fakeSha(en).slice(0, 8)}`;

const TOPIC_LABEL = {
  "/joint_states": "关节状态", "/imu": "IMU", "/action": "动作", "/tracking/current_reference": "跟踪参考",
  "/dexhand_left/cmd": "左手命令", "/dexhand_right/cmd": "右手命令",
  "/ego/left/video": "左目视频", "/ego/right/video": "右目视频", "/ego/accel": "EGO 加速度", "/ego/gyro": "EGO 陀螺仪",
};

export function emptyDraft() {
  return { acked: {}, l3: {} };
}

/** 回放视图状态: building | ready | env_missing | exited | no_raw | legacy. */
function replayState(x, state) {
  const f = x.f;
  if (!f.raw) return { state: "no_raw", message: "本机无原始数据, 请先回传" };
  if (x.legacy) return { state: "legacy", message: legacyReason(x.session.schema_version) };
  const building = x.active?.job.kind === "replay_build" ? x.active.item : null;
  if (building) return { state: "building", stageText: building.stageText, progress: building.progress, jobId: x.active.job.id };
  if (state.demo.replayEnvMissing) return { state: "env_missing" };
  if (x.replayValid) {
    if (state.demo.viewerExited && state.viewers.has(f.id)) return { state: "exited" };
    return { state: state.viewers.has(f.id) ? "ready" : "opening", viewerId: state.viewers.get(f.id) };
  }
  if (state.readOnly) return { state: "permission_required", message: "回放缓存需要生成或重建，请先接管操作" };
  const failed = state.replayFailures[f.id];
  if (failed) return { state: "failed", message: failed };
  return { state: "opening" };
}

export function qcView(f, ctx, state) {
  const x = facts(f, ctx);
  const s = x.session;
  const draft = state.qcDrafts[f.id] || emptyDraft();
  const replay = x.replayValid ? f.replay : null;
  const ego = !!s?.ego_enabled;
  const rs = replayState(x, state);

  const allCounts = s ? s.topics.every((t) => s.message_counts[t] > 0) : false;
  const l1 = [
    { key: "verified", label: "下载校验通过", pass: x.localVerified, detail: x.localVerified ? `下载时已校验 · 来源 ${f.transfer.host}` : "无匹配的完成传输记录 (本机存在 · 未经系统回传校验)" },
    { key: "saved", label: "板端结果为已保存 (saved)", pass: s?.status === "saved", detail: s ? `session.json status = ${s.status}` : "—" },
    { key: "topics", label: `预期话题齐全且消息数 > 0 (${s?.topics.length ?? 0} 路)`, pass: !!s && !s.missing_topics.length && allCounts, detail: s?.missing_topics.length ? `缺失 ${s.missing_topics.join(", ")}` : "全部话题有消息" },
    { key: "report", label: "回放报告生成完整 (complete)", pass: replay ? true : rs.state === "building" ? null : false, detail: replay ? "report.json status = complete" : rs.state === "building" ? "生成中…" : "未生成" },
  ];
  const warnings = (replay?.warnings || []).map((w, i) => {
    const key = warningKey(i, w.en);
    return { key, en: w.en, zh: w.zh, acked: draft.acked[key] === replay.rrd_sha256 };
  });
  const l1Pass = l1.every((i) => i.pass === true);
  const suggested = !replay ? null : !l1Pass ? "rejected" : warnings.length ? "conditional" : "passed";

  const l2 = replay ? Object.entries(replay.topics).map(([topic, v]) => ({
    topic, label: TOPIC_LABEL[topic] || topic, ego: isEgoTopic(topic),
    count: v.count, hz: v.rate_hz, max_gap: v.max_interval_ms, stale: v.gaps_over_threshold,
    seq: v.sequence_missing, nonfinite: Object.values(v.nonfinite_values).reduce((a, b) => a + b, 0),
  })) : [];
  const videos = replay && ego ? Object.keys(replay.videos).map((topic) => ({
    topic, label: topic.includes("left") ? "左目" : "右目", frames: replay.videos[topic].frames,
    duration: ((replay.topics[topic].last_time_ns - replay.topics[topic].first_time_ns) / 1000).toFixed(1),
  })) : [];

  const l3 = [
    { key: "continuous", label: "身体与双手曲线连续" },
    { key: "follow", label: "reference 与 actual 基本跟随, 无明显发散" },
    { key: "endpoints", label: "段头已处于跟随状态, 段尾回到站姿" },
    ...(ego ? [{ key: "video", label: "双目视频连续清晰" }] : []),
  ].map((i) => ({ ...i, checked: !!draft.l3[i.key] }));

  const outcome = captureOutcome(x);
  const durationS = s?.closed_time_ns ? (s.closed_time_ns - s.start_time_ns) / 1000 : 0;
  return {
    session_id: f.id,
    task: x.batch?.task || s?.task, batch: x.batch?.name ?? null,
    duration_s: durationS,
    ego_applicable: ego,
    replay: rs,
    viewer: { seed: f.id, duration: durationS, ego, marks: (x.sheet?.marks || []).map((m) => ({ ...m, at: fmtElapsed(m.elapsed_s) })), videoFrames: videos },
    l1: { items: l1, pass: l1Pass, warnings },
    l2: { rows: l2, videos, hasEgo: ego },
    l3,
    l4: {
      outcome, wearer: x.acc?.wearer || x.batch?.wearer || null, note: x.acc?.note || "", field_redo: x.sheet?.status === "redo",
      marks: (x.sheet?.marks || []).map((m) => ({ ...m, at: fmtElapsed(m.elapsed_s) })),
      failed_hint: outcome === "失败" ? "任务失败, 通常不合格" : null,
    },
    conclusions: QC_CONCLUSIONS,
    suggested, suggested_text: suggested ? qcText(suggested) : null,
    history: f.qc.map((r) => ({ ...r, text: qcText(r.conclusion), tone: qcTone(r.conclusion), time: fmtDateTime(r.at) })).reverse(),
    latest: f.qc.length ? f.qc[f.qc.length - 1].conclusion : null,
    archived: !!f.archive,
    redo_action: redoAction(x),
    operator_default: state.lastOperator,
  };
}
