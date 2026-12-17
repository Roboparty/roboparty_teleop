// Time, size and duration formatting. Recording ids and displayed times are Beijing time (Asia/Shanghai).

const TZ_MS = 8 * 3600e3;
const p2 = (n: number) => String(n).padStart(2, "0");

function parts(ms: number) {
  const d = new Date(ms + TZ_MS);
  return { Y: d.getUTCFullYear(), M: p2(d.getUTCMonth() + 1), D: p2(d.getUTCDate()), h: p2(d.getUTCHours()), m: p2(d.getUTCMinutes()), s: p2(d.getUTCSeconds()) };
}

/** List start time `MM-DD HH:mm:ss`. */
export function fmtStart(ms: number): string {
  const t = parts(ms);
  return `${t.M}-${t.D} ${t.h}:${t.m}:${t.s}`;
}

/** Short `MM-DD HH:mm`. */
export function fmtShort(ms: number | null | undefined): string {
  if (ms == null) return "—";
  const t = parts(ms);
  return `${t.M}-${t.D} ${t.h}:${t.m}`;
}

/** Clock `HH:mm:ss`. */
export function fmtClock(ms: number): string {
  const t = parts(ms);
  return `${t.h}:${t.m}:${t.s}`;
}

export const fmtDur = (s: number | null | undefined): string => (s == null ? "—" : `${s.toFixed(1)} s`);

/** In-recording time `00:14.2`. */
export function fmtElapsed(s: number): string {
  const m = Math.floor(s / 60);
  return `${p2(m)}:${(s - m * 60).toFixed(1).padStart(4, "0")}`;
}

const MB = 1024 * 1024;
const GB = 1024 * MB;

/** Under 1 GB whole MB, else one decimal GB. */
export function fmtBytes(b: number | null | undefined): string {
  if (b == null) return "—";
  if (b >= GB) return `${(b / GB).toFixed(1)} GB`;
  if (b >= MB) return `${Math.round(b / MB)} MB`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB`;
  return `${b} B`;
}

/** Long id elided in the middle: `20261103_...78f7`. */
export function shortId(id: string): string {
  const seg = id.split("_");
  if (seg.length < 3 || id.length <= 18) return id;
  return `${seg[0]}_...${seg[seg.length - 1].slice(-4)}`;
}

export const fmtNum = (n: number | null | undefined): string => (n == null ? "—" : n.toLocaleString("en-US"));
