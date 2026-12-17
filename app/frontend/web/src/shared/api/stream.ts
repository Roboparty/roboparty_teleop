import type {
  AppSnapshot,
  CaptureDeltaMessage,
  DataDeltaMessage,
  OperatorDeltaMessage,
  SessionMessage,
  SessionView,
  StreamSnapshotMessage,
  TasksDeltaMessage,
} from "./generated/ws-stream";
import { API_BASE, getClientId } from "./http";

export type ConnectionState = "connecting" | "connected" | "reconnecting";

/** Stream messages that carry state. Event messages are not consumed by the UI. */
export type StateMessage =
  | StreamSnapshotMessage
  | CaptureDeltaMessage
  | OperatorDeltaMessage
  | TasksDeltaMessage
  | DataDeltaMessage;

/** Session-level stream callbacks; the stream itself does not know what a login is. */
export interface SessionStreamHandlers {
  /** This connection's own `SessionView` (sent after the first snapshot and on every change). */
  onSession?: (session: SessionView) => void;
  /** The server closed the stream because the session ended; `reason` is its error code. */
  onSessionClosed?: (reason: string) => void;
}

export interface StreamHandlers extends SessionStreamHandlers {
  /** Last applied rev, so the server can replay history instead of resending a snapshot. */
  resumeFrom: () => number | null;
  onStatus: (state: ConnectionState) => void;
  onMessage: (msg: StateMessage) => void;
}

/** Close code for "no valid login session" (auth.md §4.4); such a stream must not reconnect. */
export const SESSION_CLOSE_CODE = 4401;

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
    case "data":
      return { ...snapshot, rev: msg.rev, data: msg.data };
  }
}

function buildStreamUrl(since: number | null): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const params = new URLSearchParams({ client_id: getClientId() });
  if (since !== null) params.set("since", String(since));
  return `${proto}//${window.location.host}${API_BASE}/stream?${params.toString()}`;
}

function parseMessage(raw: unknown): StateMessage | SessionMessage | null {
  try {
    const msg = JSON.parse(String(raw)) as { type?: unknown };
    return msg.type === "snapshot" || msg.type === "delta" || msg.type === "session"
      ? (msg as StateMessage | SessionMessage)
      : null;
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
      const msg = parseMessage(ev.data);
      if (msg?.type === "session") handlers.onSession?.(msg.data);
      else if (msg) handlers.onMessage(msg);
    };
    ws.onclose = (ev) => {
      ws = null;
      if (closed) return;
      if (ev.code === SESSION_CLOSE_CODE) {
        closed = true;
        handlers.onSessionClosed?.(ev.reason);
        return;
      }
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
