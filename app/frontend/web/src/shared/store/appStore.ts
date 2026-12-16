import { create } from "zustand";
import type { ActivityLogEntryView, AppSnapshot, ConfirmPrompt, ErrorDetail } from "../api/generated/ws-stream";
import { claimOperator, fetchSnapshot, getClientId, postCommand } from "../api/http";
import { applyStreamMessage, connectStream, type ConnectionState, type SessionStreamHandlers } from "../api/stream";

const PAGE_OPERATOR = "操作员 (页面)";
const PAGE_LOG_LIMIT = 30;
/** Rejections already explained elsewhere (header status, login page); never echoed into the shared log. */
const UNLOGGED_REJECTIONS = new Set(["NOT_OPERATOR", "ACCOUNT_WATCH_ONLY"]);

export type NoteLevel = "info" | "ok" | "warn" | "error";

/**
 * An activity-log line only this tab shows (e.g. account events: they differ per browser, so they
 * never go into the shared backend log). `anchor` is the newest backend log id when it was written,
 * which places it among backend entries; null until the first snapshot is known.
 */
export interface PageLogEntry {
  seq: number;
  anchor: number | null;
  time: string;
  who: string;
  text: string;
  level: NoteLevel;
}

export interface PendingConfirmDialog {
  cmd: string;
  args: Record<string, unknown>;
  who?: string;
  prompt: ConfirmPrompt;
}

export interface CommandOutcome {
  ok: boolean;
  error?: string;
  status?: "failed" | "unknown";
}

interface AppStoreState {
  clientId: string;
  connection: ConnectionState;
  snapshot: AppSnapshot | null;
  confirmDialog: PendingConfirmDialog | null;
  pageLog: PageLogEntry[];
  /** Open the state stream for the app's lifetime; session callbacks are forwarded to the stream. */
  connect: (session?: SessionStreamHandlers) => () => void;
  sendCommand: (
    cmd: string,
    args?: Record<string, unknown>,
    opts?: { confirmToken?: string; who?: string },
  ) => Promise<CommandOutcome>;
  confirmPendingDialog: () => Promise<void>;
  dismissConfirmDialog: () => void;
  claimControl: () => Promise<void>;
  logLocalNote: (text: string, level?: NoteLevel) => Promise<void>;
  appendPageLog: (level: NoteLevel, text: string, who: string) => void;
  /** Forget everything shown for the previous login (state, open confirmation, page log). */
  resetSessionData: () => void;
}

function describe(detail: ErrorDetail): string {
  return [detail.problem, detail.next_step].filter(Boolean).join(" ");
}

/** One row of 「最近操作」, from the backend log or this tab's page log; `key` is unique across both. */
export interface ActivityRow {
  key: string;
  time: string;
  who: string;
  text: string;
  level: NoteLevel;
}

/**
 * Backend entries (newest first, rising ids) with this tab's page entries slotted in by anchor: a
 * page entry is newer than every backend entry it saw when written and older than any that came after.
 */
export function mergeActivityLog(backend: ActivityLogEntryView[], page: PageLogEntry[]): ActivityRow[] {
  const rows: ActivityRow[] = [];
  let p = 0;
  const pageRow = (e: PageLogEntry): ActivityRow => ({ key: `page-${e.seq}`, time: e.time, who: e.who, text: e.text, level: e.level });
  for (const entry of backend) {
    while (p < page.length && (page[p].anchor === null || page[p].anchor! >= entry.id)) rows.push(pageRow(page[p++]));
    rows.push({ key: `log-${entry.id}`, time: entry.time, who: entry.who, text: entry.text, level: entry.level });
  }
  while (p < page.length) rows.push(pageRow(page[p++]));
  return rows;
}

const newestLogId = (snapshot: AppSnapshot | null): number | null =>
  snapshot ? (snapshot.capture.log[0]?.id ?? 0) : null;

/** Entries written before any snapshot was known sit just above the first snapshot's newest entry. */
function anchorPending(pageLog: PageLogEntry[], snapshot: AppSnapshot | null): PageLogEntry[] {
  const anchor = newestLogId(snapshot);
  if (anchor === null || !pageLog.some((e) => e.anchor === null)) return pageLog;
  return pageLog.map((e) => (e.anchor === null ? { ...e, anchor } : e));
}

const pad2 = (n: number) => String(n).padStart(2, "0");
const clockNow = () => {
  const d = new Date();
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
};

export const useAppStore = create<AppStoreState>((set, get) => {
  /** HTTP snapshots can land after newer stream state; never let them roll rev back. */
  const refreshSnapshot = async (isActive = () => true) => {
    const res = await fetchSnapshot();
    if (res.kind !== "ok" || !isActive()) return;
    const snap = res.data;
    set((prev) =>
      !prev.snapshot || snap.rev >= prev.snapshot.rev ? { snapshot: snap, pageLog: anchorPending(prev.pageLog, snap) } : prev,
    );
  };

  const note = (text: string, level: NoteLevel, who = PAGE_OPERATOR) => postCommand("note", { text, level }, { who });
  let pageLogSeq = 0;

  return {
    clientId: getClientId(),
    connection: "connecting",
    snapshot: null,
    confirmDialog: null,
    pageLog: [],

    connect: (session = {}) => {
      // First paint should not wait on the WS upgrade; the stream recovers if this fails.
      let active = true;
      void refreshSnapshot(() => active);
      const disconnect = connectStream({
        ...session,
        resumeFrom: () => get().snapshot?.rev ?? null,
        onStatus: (connection) => set({ connection }),
        onMessage: (msg) =>
          set((prev) => {
            const snapshot = applyStreamMessage(prev.snapshot, msg);
            return snapshot === prev.snapshot ? prev : { snapshot, pageLog: anchorPending(prev.pageLog, snapshot) };
          }),
      });
      return () => {
        active = false;
        disconnect();
      };
    },

    sendCommand: async (cmd, args = {}, opts = {}) => {
      const res = await postCommand(cmd, args, opts);
      if (res.kind === "confirm") {
        set({ confirmDialog: { cmd, args, who: opts.who, prompt: res.prompt } });
        return { ok: false };
      }
      if (res.kind === "error") {
        // Route hard-limit rejections and errors into activity log (design.md §6.2 / §7.1).
        // A 401 means the session is gone: the page is leaving for the login page.
        if (cmd !== "note" && res.status !== 401 && !UNLOGGED_REJECTIONS.has(res.detail.code)) {
          void note(res.detail.problem, "warn", opts.who || PAGE_OPERATOR);
        }
        return { ok: false, error: describe(res.detail) };
      }
      // Without a live stream the receipt is the only signal, so pull fresh state.
      if (get().connection !== "connected") void refreshSnapshot();
      const { status, error } = res.data;
      if (status === "failed" || status === "unknown") {
        const fallback = status === "unknown" ? "操作结果未知, 请先重新检查" : "操作失败";
        return { ok: false, status, error: error ? describe(error) : fallback };
      }
      return { ok: true };
    },

    confirmPendingDialog: async () => {
      const dialog = get().confirmDialog;
      if (!dialog) return;
      set({ confirmDialog: null });
      const resolver = dialog.prompt.resolve_cmd;
      await get().sendCommand(resolver || dialog.cmd, resolver ? {} : dialog.args, {
        confirmToken: dialog.prompt.token,
        who: dialog.who,
      });
    },

    dismissConfirmDialog: () => set({ confirmDialog: null }),

    claimControl: async () => {
      // A failed claim is almost always a lost backend, which the connection banner already shows.
      const res = await claimOperator();
      if (res.kind !== "ok") return;
      set((prev) => (prev.snapshot ? { snapshot: { ...prev.snapshot, operator: res.data } } : prev));
    },

    logLocalNote: async (text, level = "info") => {
      await note(text, level);
    },

    appendPageLog: (level, text, who) =>
      set((prev) => {
        const entry: PageLogEntry = { seq: ++pageLogSeq, anchor: newestLogId(prev.snapshot), time: clockNow(), who, text, level };
        return { pageLog: [entry, ...prev.pageLog].slice(0, PAGE_LOG_LIMIT) };
      }),

    resetSessionData: () => set({ snapshot: null, confirmDialog: null, pageLog: [] }),
  };
});
