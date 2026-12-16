import { create } from "zustand";
import type { SessionView } from "../../shared/api/generated/ws-stream";
import { fetchSession, logout as logoutRequest, occupySeat, setSessionLostHandler } from "../../shared/api/http";
import { useAppStore } from "../../shared/store/appStore";
import {
  EXPIRY_WARN_MS,
  describeTransitions,
  enteredLine,
  expiryLine,
  leaveReasonFor,
  type LeaveReason,
  type LogLine,
} from "./sessionEvents";

/**
 * The browser's login session (auth/design.md). The backend owns every fact (mode, seat, places);
 * this store only mirrors the latest `SessionView`, turns its changes into activity-log lines and
 * decides when the page has to go back to the login page.
 */

/** `unknown` until the saved session has been checked on page load. */
export type AuthStatus = "unknown" | "anonymous" | "authenticated";

const LOG_SOURCE = "账号";
const LAST_ACCOUNT_KEY = "rp_app_last_account";
const EXPIRES_AT_KEY = "rp_app_session_expires_at";

interface AuthState {
  status: AuthStatus;
  session: SessionView | null;
  /** Why the page left (or never entered) the app; shown on the login page. */
  leaveReason: LeaveReason | null;
  occupying: boolean;
  loggingOut: boolean;
  /** Check the browser's saved session once on page load. */
  restore: () => Promise<void>;
  /** Enter the app with a session just returned by `POST /auth/login`. */
  adopt: (session: SessionView) => void;
  /** A `session` stream push for this browser. */
  applySession: (session: SessionView) => void;
  /** 「在此处操作」. */
  occupy: () => Promise<void>;
  logout: () => Promise<void>;
  /** The backend says the session is gone (a 401 or a 4401 close); `code` is its error code. */
  leaveFor: (code: string) => void;
}

/* -- Browser memory: the last account (prefills the form) and the session's fixed expiry -- */

function readKey(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeKey(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // Storage blocked: the form just is not prefilled and expiry reads as a plain invalid session.
  }
}

/** The account that last entered the app in this browser. */
export const rememberedAccount = (): string => readKey(LAST_ACCOUNT_KEY) ?? "";

/* -- Store -- */

let restoring: Promise<void> | null = null;
let expiryTimer: ReturnType<typeof setTimeout> | null = null;

function log([level, text]: LogLine): void {
  useAppStore.getState().appendPageLog(level, text, LOG_SOURCE);
}

function clearExpiryTimer(): void {
  if (expiryTimer !== null) clearTimeout(expiryTimer);
  expiryTimer = null;
}

export const useAuthStore = create<AuthState>((set, get) => {
  /** Warn once, ten minutes before the fixed expiry (immediately if already inside that window). */
  const armExpiryWarning = (session: SessionView) => {
    clearExpiryTimer();
    const delay = Date.parse(session.expires_at) - EXPIRY_WARN_MS - Date.now();
    expiryTimer = setTimeout(() => {
      expiryTimer = null;
      if (get().session?.session_id === session.session_id) log(expiryLine(session.expires_at));
    }, Math.max(0, delay));
  };

  const enter = (session: SessionView, how: "login" | "restore") => {
    writeKey(LAST_ACCOUNT_KEY, session.account);
    writeKey(EXPIRES_AT_KEY, session.expires_at);
    useAppStore.getState().resetSessionData();
    set({ status: "authenticated", session, leaveReason: null, occupying: false, loggingOut: false });
    log(enteredLine(session, how));
    armExpiryWarning(session);
  };

  const leave = (reason: LeaveReason) => {
    if (get().status !== "authenticated") return;
    clearExpiryTimer();
    writeKey(EXPIRES_AT_KEY, null);
    useAppStore.getState().resetSessionData();
    set({ status: "anonymous", session: null, leaveReason: reason, occupying: false, loggingOut: false });
  };

  return {
    status: "unknown",
    session: null,
    leaveReason: null,
    occupying: false,
    loggingOut: false,

    restore: () => {
      if (get().status !== "unknown") return Promise.resolve();
      restoring ??= (async () => {
        const res = await fetchSession();
        if (res.kind === "ok") return enter(res.data, "restore");
        // No answer: the saved session may still be valid, so it is kept for a reload.
        if (res.status !== 401) return set({ status: "anonymous", leaveReason: "unavailable" });
        const reason = leaveReasonFor(res.detail.code, { expiresAt: readKey(EXPIRES_AT_KEY) });
        writeKey(EXPIRES_AT_KEY, null);
        // A browser that was simply never logged in gets no notice.
        set({ status: "anonymous", leaveReason: reason === "invalid" ? null : reason });
      })().finally(() => {
        restoring = null;
      });
      return restoring;
    },

    adopt: (session) => enter(session, "login"),

    applySession: (next) => {
      const prev = get().session;
      if (!prev || next.session_id !== prev.session_id) return;
      set({ session: next });
      // While 「在此处操作」 is pending its own reply writes the outcome; the push must not echo it.
      if (!get().occupying) describeTransitions(prev, next).forEach(log);
    },

    occupy: async () => {
      const session = get().session;
      if (!session || get().occupying) return;
      set({ occupying: true });
      const res = await occupySeat();
      if (get().session?.session_id !== session.session_id) return; // Left meanwhile (a 401 is handled there).
      set({ occupying: false });
      if (res.kind === "ok") {
        set({ session: res.data });
        log(["ok", `已在此处获得账号 ${res.data.account} 的操作权.`]);
      } else if (res.status === 0) {
        log(["error", "后端服务 无法连接. 请确认后端已启动后重试."]);
      } else {
        const { object, problem, next_step: nextStep } = res.detail;
        log(["error", [object, problem, nextStep].filter(Boolean).join(" ")]);
      }
    },

    logout: async () => {
      const session = get().session;
      if (!session || get().loggingOut) return;
      set({ loggingOut: true });
      const res = await logoutRequest();
      if (get().session?.session_id !== session.session_id) return; // Already left, e.g. via the stream close.
      if (res.kind === "ok") return leave("logout");
      set({ loggingOut: false });
      log(["error", "后端服务 无法连接, 退出登录失败. 请确认后端已启动后重试."]);
    },

    leaveFor: (code) => {
      // Our own logout closes the stream with AUTH_REQUIRED before its reply arrives.
      if (get().loggingOut && code === "AUTH_REQUIRED") return leave("logout");
      leave(leaveReasonFor(code, { expiresAt: get().session?.expires_at }));
    },
  };
});

setSessionLostHandler((code) => useAuthStore.getState().leaveFor(code));
