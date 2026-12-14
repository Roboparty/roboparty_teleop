import { create } from "zustand";
import type { AppSnapshot, ConfirmPrompt, ErrorDetail } from "../api/generated/ws-stream";
import { claimOperator, fetchSnapshot, getClientId, postCommand } from "../api/http";
import { applyStreamMessage, connectStream, type ConnectionState } from "../api/stream";

const PAGE_OPERATOR = "操作员 (页面)";

type NoteLevel = "info" | "ok" | "warn" | "error";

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
  connect: () => () => void;
  sendCommand: (
    cmd: string,
    args?: Record<string, unknown>,
    opts?: { confirmToken?: string; who?: string },
  ) => Promise<CommandOutcome>;
  confirmPendingDialog: () => Promise<void>;
  dismissConfirmDialog: () => void;
  claimControl: () => Promise<void>;
  logLocalNote: (text: string, level?: NoteLevel) => Promise<void>;
}

function describe(detail: ErrorDetail): string {
  return [detail.problem, detail.next_step].filter(Boolean).join(" ");
}

export const useAppStore = create<AppStoreState>((set, get) => {
  /** HTTP snapshots can land after newer stream state; never let them roll rev back. */
  const refreshSnapshot = async (isActive = () => true) => {
    const res = await fetchSnapshot();
    if (res.kind !== "ok" || !isActive()) return;
    const snap = res.data;
    set((prev) => (!prev.snapshot || snap.rev >= prev.snapshot.rev ? { snapshot: snap } : prev));
  };

  const note = (text: string, level: NoteLevel, who = PAGE_OPERATOR) => postCommand("note", { text, level }, { who });

  return {
    clientId: getClientId(),
    connection: "connecting",
    snapshot: null,
    confirmDialog: null,

    connect: () => {
      // First paint should not wait on the WS upgrade; the stream recovers if this fails.
      let active = true;
      void refreshSnapshot(() => active);
      const disconnect = connectStream({
        resumeFrom: () => get().snapshot?.rev ?? null,
        onStatus: (connection) => set({ connection }),
        onMessage: (msg) =>
          set((prev) => {
            const snapshot = applyStreamMessage(prev.snapshot, msg);
            return snapshot === prev.snapshot ? prev : { snapshot };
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
        if (cmd !== "note" && res.detail.code !== "NOT_OPERATOR") {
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
  };
});
