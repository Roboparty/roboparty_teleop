// 文件事实的模拟生成: 板端 v6 录制器的 session.json, rp_teleop 回传记录 transfers/<id>.json 与离线回放 report.json.
// 字段与后端文档 §10.2 一致: 文件中没有 duration_s 与 counts_final (由后端派生).
import { fakeSha, seeded } from "./format.js";

export const ROBOT_HOST = "192.168.137.250";
export const REMOTE_ROOT = "/home/robo/rp1_deploy_wbc/recordings/raw";
export const REPLAY_OPTIONS = { cache_version: 4, preview_width: 960, stale_ms: 100, hand_stale_ms: 250 };

// 模拟源文件哈希和 .rrd 实测值。真实适配器必须读取文件并计算 SHA256。
export function replaySignature(session, options = REPLAY_OPTIONS, sourceHashes = {}) {
  return { ...REPLAY_OPTIONS, ...options, hashes: {
    "session.json": fakeSha(JSON.stringify(session)),
    "bag/bag_0.mcap": fakeSha(`${session.session_id}/bag_0.mcap`),
    "bag/metadata.yaml": fakeSha(`${session.session_id}/metadata.yaml`), ...sourceHashes,
  } };
}
const canonical = (value) => JSON.stringify(value, (_, v) => v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b))) : v);
export function replayValid(f, options = REPLAY_OPTIONS) {
  const report = f.replay;
  if (!f.raw || !report || report.status !== "complete") return false;
  const { source, ...previous } = report.signature || {};
  return canonical(previous) === canonical(replaySignature(f.session, options, f.sourceHashes))
    && report.rrd_bytes === f.replayFile?.bytes && report.rrd_sha256 === f.replayFile?.sha256;
}

export const LOCAL_ROOT = "/home/operator/roboparty_teleop/rp_teleop/recordings";

// 机器人 6 路 (话题, 名义频率 Hz, 新鲜度阈值 ms); 启用 EGO 时前置 4 路, 共 10 路. EGO 话题带设备序号.
export const ROBOT_TOPICS = [
  ["/joint_states", 50, 100], ["/imu", 200, 100], ["/action", 50, 100], ["/tracking/current_reference", 50, 100],
  ["/dexhand_left/cmd", 30, 250], ["/dexhand_right/cmd", 30, 250],
];
export const EGO_TOPICS = [["/ego/left/video", 30, 100], ["/ego/right/video", 30, 100], ["/ego/accel", 200, 100], ["/ego/gyro", 200, 100]];
const TOPIC_META = Object.fromEntries([...ROBOT_TOPICS, ...EGO_TOPICS].map(([t, hz, fresh]) => [t, { hz, fresh, ego: t.startsWith("/ego/") }]));
export const isEgoTopic = (t) => !!TOPIC_META[t]?.ego;
export const isVideoTopic = (t) => t.endsWith("/video");

/** v6 session.json. status = "recording" 时 closed_time_ns 为空, message_counts 全为 0 (只在收尾时写入). */
export function makeSession({ id, startMs, durS, task, ego = false, status = "saved", error = null, missing = [], queueDropped = 0, schema = 6 }) {
  const topics = [...(ego ? EGO_TOPICS : []), ...ROBOT_TOPICS].map(([t]) => t);
  const closed = status === "recording" ? null : startMs + Math.round(durS * 1000);
  const counts = {};
  for (const t of topics) counts[t] = closed == null || missing.includes(t) ? 0 : Math.round(TOPIC_META[t].hz * durS * (0.995 + seeded(id + t)() * 0.004));
  return {
    schema_version: schema,
    session_id: id,
    request_id: `req_${id.slice(-6)}`,
    path: `${REMOTE_ROOT}/${id}`,
    status,
    error,
    start_time_ns: startMs,
    closed_time_ns: closed,
    task,
    topics,
    ego_enabled: ego,
    ...(ego ? { ego: { serial: "EGO-2406-0187", name: "RP Ego Stereo", firmware: "1.4.2", sdk_version: "0.9.8", width: 1280, height: 720, codec: "h264", fps: 30, imu_rate: 200 } } : {}),
    queue_dropped: queueDropped,
    message_counts: counts,
    missing_topics: closed == null ? [] : missing,
    timezone: "Asia/Shanghai",
    timestamp_source: "host_receive_time",
  };
}

/** 录制目录文件清单 (回传记录中的源端文件与 SHA256). */
export function sessionFiles(session, bytes) {
  return [
    { path: "session.json", bytes: 2380 + session.topics.length * 40, sha256: fakeSha(`${session.session_id}/session.json`) },
    { path: "bag/metadata.yaml", bytes: 3100 + session.topics.length * 260, sha256: fakeSha(`${session.session_id}/metadata.yaml`) },
    { path: "bag/bag_0.mcap", bytes: bytes - 6000, sha256: fakeSha(`${session.session_id}/bag_0.mcap`) },
  ];
}

/** transfers/<id>.json: status = transferring | complete | failed | interrupted. */
export function makeTransfer(session, bytes, { status = "complete", startedAt, completedAt = null, host = ROBOT_HOST, remoteRoot = REMOTE_ROOT } = {}) {
  return {
    session_id: session.session_id,
    status,
    host,
    remote_root: remoteRoot,
    started_at: startedAt,
    completed_at: status === "complete" ? completedAt : null,
    source: { files: sessionFiles(session, bytes) },
  };
}

/**
 * replay/<id>/report.json. warnings 为英文字符串 (无编号, 无时刻); 原型同时携带后端生成的中文释义 (zh).
 * 统计字段: count, rate_hz, max_interval_ms, gaps_over_threshold, sequence_missing (仅 EGO), nonfinite_values.
 */
export function makeReport(session, { warnings = [], tweaks = {}, rrdBytes } = {}) {
  const r = seeded(`report:${session.session_id}`);
  const dur = (session.closed_time_ns - session.start_time_ns) / 1000;
  const topics = {};
  const videos = {};
  for (const t of session.topics) {
    const meta = TOPIC_META[t];
    const count = session.message_counts[t];
    const tw = tweaks[t] || {};
    topics[t] = {
      count,
      rate_hz: count ? +(count / dur).toFixed(2) : 0,
      max_interval_ms: count ? +(tw.max_interval_ms ?? (1000 / meta.hz) * (1.6 + r() * 1.2)).toFixed(1) : null,
      gaps_over_threshold: tw.gaps ?? 0,
      sequence_missing: meta.ego ? (tw.seq ?? 0) : null,
      nonfinite_values: tw.nonfinite ? { position: tw.nonfinite } : {},
      first_time_ns: session.start_time_ns + 20 + Math.round(r() * 40),
      last_time_ns: session.closed_time_ns - 30 - Math.round(r() * 60),
    };
    if (isVideoTopic(t)) videos[t] = { frames: count - (tw.dropFrames ?? 0) };
  }
  return {
    status: "complete",
    signature: replaySignature(session),
    rrd_bytes: rrdBytes ?? Math.round(session.topics.length * dur * 210_000),
    rrd_sha256: fakeSha(`rrd:${session.session_id}`),
    warnings,
    topics,
    videos,
  };
}

/** 平滑派生 smoothing_report.json (仅腰部与双臂). */
export function makeSmoothing(sourceId, { sigma = 60, gap = 100 } = {}) {
  const r = seeded(`smooth:${sourceId}:${sigma}`);
  const joints = ["waist_roll_joint", "waist_yaw_joint", "left_shoulder_pitch_joint", "left_shoulder_roll_joint", "left_shoulder_yaw_joint", "left_elbow_joint", "left_wrist_roll_joint", "left_wrist_yaw_joint", "left_wrist_pitch_joint", "right_shoulder_pitch_joint", "right_shoulder_roll_joint", "right_shoulder_yaw_joint", "right_elbow_joint", "right_wrist_roll_joint", "right_wrist_yaw_joint", "right_wrist_pitch_joint"].map((joint) => {
    const raw = 0.02 + r() * 0.03;
    return { joint, rms_change_rad: 0.004 + r() * 0.008, max_change_rad: 0.02 + r() * 0.02,
      raw_max_step_rad: raw * 3, smooth_max_step_rad: raw * 1.5,
      raw_rms_step_rad: raw, smooth_rms_step_rad: raw * (0.32 + r() * 0.18) };
  });
  return { sigma_ms: sigma, gap_ms: gap, joints };
}
