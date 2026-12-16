import type {
  AppSnapshot,
  CaptureDeltaMessage,
  OperatorDeltaMessage,
  StreamSnapshotMessage,
  TasksDeltaMessage,
} from "./generated/ws-stream";
import { API_BASE, getClientId } from "./http";

export type ConnectionState = "connecting" | "connected" | "reconnecting";

/** Stream messages that carry state. Event messages are not consumed by the UI. */
export type StateMessage = StreamSnapshotMessage | CaptureDeltaMessage | OperatorDeltaMessage | TasksDeltaMessage;

export interface StreamHandlers {
  /** Last applied rev, so the server can replay history instead of resending a snapshot. */
  resumeFrom: () => number | null;
  onStatus: (state: ConnectionState) => void;
  onMessage: (msg: StateMessage) => void;
}

const INITIAL_BACKOFF_MS = 500;
const MAX_BACKOFF_MS = 5000;

/** Pure merge of one stream message; returns the input reference when nothing changes. */
export function applyStreamMessage(snapshot: AppSnapshot | null, msg: StateMessage): AppSnapshot | null {
  if (msg.type === "snapshot") return msg.data;
  if (!snapshot) return snapshot;
  switch (msg.topic) {
    case "capture":
      return { ...snapshot, rev: msg.rev, capture: msg.data };
    case "operator":
      return { ...snapshot, rev: msg.rev, operator: msg.data };
    case "tasks":
      return { ...snapshot, rev: msg.rev, tasks: msg.data };
  }
}

function buildStreamUrl(since: number | null): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const params = new URLSearchParams({ client_id: getClientId() });
  if (since !== null) params.set("since", String(since));
  return `${proto}//${window.location.host}${API_BASE}/stream?${params.toString()}`;
}

function parseStateMessage(raw: unknown): StateMessage | null {
  try {
    const msg = JSON.parse(String(raw)) as { type?: unknown };
    return msg.type === "snapshot" || msg.type === "delta" ? (msg as StateMessage) : null;
  } catch {
    return null;
  }
}

/** Opens the state stream with exponential-backoff reconnect. Returns a disposer. */
export function connectStream(handlers: StreamHandlers): () => void {
  let closed = false;
  let ws: WebSocket | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let backoffMs = INITIAL_BACKOFF_MS;

  const open = () => {
    if (closed) return;
    const since = handlers.resumeFrom();
    handlers.onStatus(since === null ? "connecting" : "reconnecting");
    ws = new WebSocket(buildStreamUrl(since));

    ws.onopen = () => {
      backoffMs = INITIAL_BACKOFF_MS;
      if (!closed) handlers.onStatus("connected");
    };
    ws.onmessage = (ev) => {
      if (closed) return;
      const msg = parseStateMessage(ev.data);
      if (msg) handlers.onMessage(msg);
    };
    ws.onclose = () => {
      ws = null;
      if (closed) return;
      handlers.onStatus("reconnecting");
      const delay = backoffMs;
      backoffMs = Math.min(backoffMs * 1.8, MAX_BACKOFF_MS);
      retryTimer = setTimeout(open, delay);
    };
    ws.onerror = () => ws?.close();
  };

  open();

  return () => {
    closed = true;
    if (retryTimer !== null) clearTimeout(retryTimer);
    ws?.close();
  };
}
