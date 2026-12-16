import type { PlaceView } from "../../shared/api/generated/ws-stream";

/* Text formatting for login session facts. Pure; times are ISO strings from the backend. */

const pad2 = (n: number) => String(n).padStart(2, "0");

/** "13:40" in the browser's local time. */
export function clockTime(iso: string): string {
  const d = new Date(iso);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/** "今天 13:40" / "明天 01:40" / "昨天 …" / "12月14日 13:40", relative to `now`. */
export function dayTime(iso: string, now: number = Date.now()): string {
  const d = new Date(iso);
  const dayStart = (t: Date) => new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime();
  const diff = Math.round((dayStart(d) - dayStart(new Date(now))) / 86_400_000);
  const day = diff === 0 ? "今天" : diff === 1 ? "明天" : diff === -1 ? "昨天" : `${d.getMonth() + 1}月${d.getDate()}日`;
  return `${day} ${clockTime(iso)}`;
}

/** Whole minutes as "5 分钟", otherwise "45 秒" / "2 分 15 秒" (auth/design.md §5). */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s >= 60 && s % 60 === 0) return `${s / 60} 分钟`;
  if (s > 60) return `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
  return `${s} 秒`;
}

/** "192.168.1.23 · Chrome · Windows". */
export function placeLine(place: Pick<PlaceView, "ip" | "agent">): string {
  return [place.ip, place.agent].filter(Boolean).join(" · ");
}

/** "在线" or "离线 25 秒" for another place's presence. */
export function presenceText(place: Pick<PlaceView, "online" | "last_seen_at">, now: number = Date.now()): string {
  if (place.online) return "在线";
  return `离线 ${formatDuration(Math.max(1, (now - Date.parse(place.last_seen_at)) / 1000))}`;
}
