import type { SessionView } from "../../shared/api/generated/ws-stream";
import type { NoteLevel } from "../../shared/store/appStore";
import { clockTime } from "./format";

/* What the activity log says about the login session (auth/design.md §8), and why a page left for
   the login page. Pure functions: the session store decides when to call them. */

export type LogLine = readonly [level: NoteLevel, text: string];

/** Why the login page is shown; selects its one-line notice (auth/design.md §4.3). */
export type LeaveReason = "expired" | "logout" | "kicked" | "invalid" | "unavailable";

export const EXPIRY_WARN_MS = 10 * 60 * 1000;

const where = (s: SessionView) => s.occupied_by?.ip || "未知来源";

/** The line written when a session is entered by logging in or by restoring it on page load. */
export function enteredLine(session: SessionView, how: "login" | "restore"): LogLine {
  const acc = session.account;
  if (session.mode === "watch") {
    if (session.account_free) return ["info", `账号 ${acc} 的操作权已释放。可点「在此处操作」开始操作。`];
    if (session.occupied_by?.online === false) {
      return ["warn", `账号 ${acc} 的此前会话已离线，操作权暂时保留。本处为只读观看。`];
    }
    return how === "login"
      ? ["warn", `账号 ${acc} 已在另一处登录 (${where(session)}). 本处为只读观看.`]
      : ["warn", `本处为只读观看: 账号 ${acc} 已在另一处操作.`];
  }
  return how === "login" ? ["ok", `已登录 ${acc}.`] : ["info", `已恢复登录 ${acc}.`];
}

/** Changes between two pushes of the same session worth telling the user, oldest first. */
export function describeTransitions(prev: SessionView, next: SessionView): LogLine[] {
  const acc = next.account;
  const out: LogLine[] = [];
  if (prev.mode === "active" && next.mode === "watch") {
    out.push(["warn", `账号 ${acc} 已在另一处开始操作 (${where(next)}). 本处转为只读观看.`]);
  } else if (prev.mode === "watch" && next.mode === "active") {
    out.push(["ok", `已恢复账号 ${acc} 的操作权.`]);
  } else if (next.mode === "watch" && !prev.account_free && next.account_free) {
    const how = next.release_reason === "kicked" ? "已被服务端下线" : "已退出或离线";
    out.push(["info", `账号 ${acc} 在另一处${how}. 可点「在此处操作」开始操作.`]);
  }
  if (next.mode === "active") {
    const known = new Set(prev.mode === "active" ? (prev.others ?? []).map((o) => o.session_id) : []);
    for (const other of next.others ?? []) {
      if (!known.has(other.session_id)) out.push(["info", `账号 ${acc} 在另一处 (${other.ip}) 以只读方式登录.`]);
    }
  }
  return out;
}

/** The one-time warning shortly before the fixed expiry. */
export function expiryLine(expiresAt: string, now: number = Date.now()): LogLine {
  const minutes = Math.max(1, Math.round((Date.parse(expiresAt) - now) / 60_000));
  return ["warn", `登录将在 ${minutes} 分钟后 (${clockTime(expiresAt)}) 到期. 到期后需重新登录, 板端录制不受影响.`];
}

/**
 * Map a session-lost code to the login page notice. The cookie's Max-Age equals the session's
 * lifetime, so after expiry the browser stops sending it and the backend can only answer
 * AUTH_REQUIRED; a known expiry time that has passed still reads as "expired" (auth.md §10).
 */
export function leaveReasonFor(code: string, ctx: { expiresAt?: string | null; now?: number }): LeaveReason {
  if (code === "AUTH_SESSION_KICKED") return "kicked";
  if (code === "AUTH_SESSION_EXPIRED") return "expired";
  const { expiresAt, now = Date.now() } = ctx;
  return expiresAt && Date.parse(expiresAt) <= now ? "expired" : "invalid";
}
