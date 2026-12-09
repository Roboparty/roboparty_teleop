import { create } from "zustand";
import type {
  AppSnapshot,
  CaptureStateView,
  ConfirmPrompt,
  OperatorView,
  StreamDeltaMessage,
  StreamSnapshotMessage,
} from "./generated/ws-stream";
import { claimOperator, fetchSnapshot, getClientId, postCommand } from "./client";

export type ConnectionState = "connecting" | "connected" | "reconnecting" | "offline";

export interface PendingConfirmDialog {
  cmd: string;
  args: Record<string, unknown>;
  who?: string;
  prompt: ConfirmPrompt;
}

interface AppStoreState {
  clientId: string;
  connection: ConnectionState;
  snapshot: AppSnapshot | null;
  confirmDialog: PendingConfirmDialog | null;
  connect: () => () => void;
  setSnapshot: (snapshot: AppSnapshot) => void;
  sendCommand: (
    cmd: string,
    args?: Record<string, unknown>,
    opts?: { confirmToken?: string; who?: string },
  ) => Promise<{ ok: boolean; error?: string; status?: "failed" | "unknown" }>;
  confirmPendingDialog: () => Promise<void>;
  dismissConfirmDialog: () => void;
  claimControl: () => Promise<void>;
  logLocalNote: (text: string, level?: "info" | "ok" | "warn" | "error") => Promise<void>;
}

function buildStreamUrl(clientId: string, since: number | null): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const params = new URLSearchParams({ client_id: clientId });
  if (since !== null) params.set("since", String(since));
  return `${proto}//${window.location.host}/api/v1/stream?${params.toString()}`;
}

export const useAppStore = create<AppStoreState>((set, get) => ({
  clientId: getClientId(),
  connection: "connecting",
  snapshot: null,
  confirmDialog: null,

  setSnapshot: (snapshot) => set({ snapshot }),

  connect: () => {
    let closed = false;
    let ws: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let backoffMs = 500;

    // Fetch initial snapshot over HTTP immediately so first paint does not wait on WS upgrade.
    fetchSnapshot()
      .then((snap) => {
        if (!closed) {
          set((prev) => (!prev.snapshot || snap.rev >= prev.snapshot.rev ? { snapshot: snap } : prev));
        }
      })
      .catch(() => {
        /* WS reconnect will recover */
      });

    const openSocket = () => {
      if (closed) return;
      const { clientId, snapshot } = get();
      set({ connection: snapshot ? "reconnecting" : "connecting" });
      const url = buildStreamUrl(clientId, snapshot?.rev ?? null);
      ws = new WebSocket(url);

      ws.onopen = () => {
        backoffMs = 500;
        if (!closed) set({ connection: "connected" });
      };

      ws.onmessage = (ev) => {
        if (closed) return;
        try {
          const msg = JSON.parse(String(ev.data)) as StreamSnapshotMessage | StreamDeltaMessage | { type: string };
          if (msg.type === "snapshot") {
            const sm = msg as StreamSnapshotMessage;
            set({ snapshot: sm.data, connection: "connected" });
          } else if (msg.type === "delta") {
            const dm = msg as StreamDeltaMessage;
            set((prev) => {
              if (!prev.snapshot) return prev;
              if (dm.topic === "capture") {
                return {
                  snapshot: {
                    ...prev.snapshot,
                    rev: dm.rev,
                    server_time_ms: Date.now(),
                    capture: dm.data as unknown as CaptureStateView,
                  },
                };
              }
              if (dm.topic === "operator") {
                return {
                  snapshot: {
                    ...prev.snapshot,
                    rev: dm.rev,
                    operator: dm.data as unknown as OperatorView,
                  },
                };
              }
              return prev;
            });
          }
        } catch {
          /* Ignore malformed message */
        }
      };

      ws.onclose = () => {
        ws = null;
        if (closed) return;
        set({ connection: "reconnecting" });
        const delay = backoffMs;
        backoffMs = Math.min(backoffMs * 1.8, 5000);
        retryTimer = setTimeout(openSocket, delay);
      };

      ws.onerror = () => {
        ws?.close();
      };
    };

    openSocket();

    return () => {
      closed = true;
      if (retryTimer !== null) clearTimeout(retryTimer);
      ws?.close();
    };
  },

  sendCommand: async (cmd, args = {}, opts = {}) => {
    const res = await postCommand(cmd, args, opts);
    if (res.kind === "ok") {
      if (get().connection !== "connected") {
        fetchSnapshot()
          .then((snap) => set({ snapshot: snap }))
          .catch(() => {});
      }
      if (res.receipt.status === "failed" || res.receipt.status === "unknown") {
        const detail = res.receipt.error;
        const status = res.receipt.status;
        const error = detail
          ? `${detail.problem} ${detail.next_step}`.trim()
          : status === "unknown" ? "操作结果未知, 请先重新检查" : "操作失败";
        return { ok: false, status, error };
      }
      return { ok: true };
    }
    if (res.kind === "confirm") {
      set({
        confirmDialog: {
          cmd,
          args,
          who: opts.who,
          prompt: res.prompt,
        },
      });
      return { ok: false };
    }
    const text = [res.detail.problem, res.detail.next_step].filter(Boolean).join(" ");
    // Route hard-limit rejections and errors into activity log (design.md §6.2 / §7.1).
    if (cmd !== "note" && res.detail.code !== "NOT_OPERATOR") {
      void postCommand("note", { text: res.detail.problem, level: "warn" }, { who: opts.who || "操作员 (页面)" });
    }
    return { ok: false, error: text };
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
    const operator = await claimOperator();
    set((prev) => (prev.snapshot ? { snapshot: { ...prev.snapshot, operator } } : prev));
  },

  logLocalNote: async (text, level = "info") => {
    await postCommand("note", { text, level }, { who: "操作员 (页面)" });
  },
}));
