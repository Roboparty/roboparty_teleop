// 时间, 体积与时长格式. 录制编号与展示时间均为北京时间 (session.json timezone = Asia/Shanghai).

const TZ_MS = 8 * 3600e3;
const p2 = (n) => String(n).padStart(2, "0");

function parts(ms) {
  const d = new Date(ms + TZ_MS);
  return {
    Y: d.getUTCFullYear(), M: p2(d.getUTCMonth() + 1), D: p2(d.getUTCDate()),
    h: p2(d.getUTCHours()), m: p2(d.getUTCMinutes()), s: p2(d.getUTCSeconds()), ms: String(d.getUTCMilliseconds()).padStart(3, "0"),
  };
}

/** 北京时间字面量 "2026-12-14 15:14:02" → 毫秒时间戳. */
export function bj(text) {
  const [date, time = "00:00:00"] = text.split(" ");
  return Date.parse(`${date}T${time}+08:00`);
}

/** 列表开始时间 `MM-DD HH:mm:ss`. */
export function fmtStart(ms) {
  const t = parts(ms);
  return `${t.M}-${t.D} ${t.h}:${t.m}:${t.s}`;
}
/** 完整时间 `YYYY-MM-DD HH:mm:ss`. */
export function fmtDateTime(ms) {
  if (ms == null) return "—";
  const t = parts(ms);
  return `${t.Y}-${t.M}-${t.D} ${t.h}:${t.m}:${t.s}`;
}
/** 精确时间 (毫秒) `YYYY-MM-DD HH:mm:ss.SSS`. */
export function fmtPrecise(ms) {
  if (ms == null) return "—";
  const t = parts(ms);
  return `${t.Y}-${t.M}-${t.D} ${t.h}:${t.m}:${t.s}.${t.ms}`;
}
/** 时刻 `HH:mm:ss`. */
export function fmtClock(ms) {
  const t = parts(ms);
  return `${t.h}:${t.m}:${t.s}`;
}
/** 短时刻 `MM-DD HH:mm`, 用于时间线. */
export function fmtShort(ms) {
  if (ms == null) return "—";
  const t = parts(ms);
  return `${t.M}-${t.D} ${t.h}:${t.m}`;
}
/** 录制编号: 北京时间 `YYYYMMDD_HHMMSS_` + 十六进制后缀 (后缀不补零, 长度不固定). */
export function sessionIdAt(ms, hex) {
  const t = parts(ms);
  return `${t.Y}${t.M}${t.D}_${t.h}${t.m}${t.s}_${hex}`;
}

/** 时长 `42.3 s`. */
export const fmtDur = (s) => (s == null ? "—" : `${s.toFixed(1)} s`);
/** 录制内时刻 `00:14.2`. */
export function fmtElapsed(s) {
  const m = Math.floor(s / 60);
  return `${p2(m)}:${(s - m * 60).toFixed(1).padStart(4, "0")}`;
}

const MB = 1024 * 1024;
const GB = 1024 * MB;
export const mb = (n) => Math.round(n * MB);
/** 体积: < 1 GB 显示整数 MB, 否则一位小数 GB. */
export function fmtBytes(b) {
  if (b == null) return "—";
  if (b >= GB) return `${(b / GB).toFixed(1)} GB`;
  if (b >= MB) return `${Math.round(b / MB)} MB`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB`;
  return `${b} B`;
}
export const toGB = (b) => b / GB;

/** 长编号中间省略: `20261103_...78f7`. */
export function shortId(id) {
  const parts = id.split("_");
  if (parts.length < 3 || id.length <= 18) return id;
  return `${parts[0]}_...${parts[parts.length - 1].slice(-4)}`;
}

/** 确定性伪随机 (按录制编号生成稳定的模拟数值). */
export function seeded(text) {
  let h = 2166136261;
  for (const c of text) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}
/** 模拟的 SHA256 十六进制摘要 (64 位). */
export function fakeSha(text) {
  const r = seeded(`sha:${text}`);
  let out = "";
  while (out.length < 64) out += Math.floor(r() * 16).toString(16);
  return out;
}
