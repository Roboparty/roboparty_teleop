import type {
  AppSnapshot,
  CommandReceipt,
  ConfirmPrompt,
  ConfirmRequiredResponse,
  ErrorDetail,
  OperatorView,
  SessionView,
  TaskDetailView,
  TaskListView,
  TaskReportRetryView,
  TaskSyncResultView,
} from "./generated/ws-stream";

export const API_BASE = "/api/v1";

const CLIENT_ID_KEY = "rp_app_client_id";
const CLIENT_ID_HEADER = "X-RP-Client-Id";

const NETWORK_ERROR: ErrorDetail = {
  code: "NETWORK_ERROR",
  object: "后端连接",
  problem: "无法连接到本机后端服务.",
  next_step: "请确认后端已启动并刷新页面.",
};

const INVALID_RESPONSE: ErrorDetail = {
  code: "INVALID_RESPONSE",
  object: "后端服务",
  problem: "后端返回的响应格式无效.",
  next_step: "请刷新页面并检查当前状态.",
};

export type ApiResult<T> =
  | { kind: "ok"; data: T }
  | { kind: "error"; detail: ErrorDetail; status: number };

export type CommandCallResult = ApiResult<CommandReceipt> | { kind: "confirm"; prompt: ConfirmPrompt };

/** 401 codes meaning the login session is gone (auth.md §4.4); the session owner decides where to go. */
export const SESSION_LOST_CODES = ["AUTH_REQUIRED", "AUTH_SESSION_EXPIRED", "AUTH_SESSION_KICKED"] as const;

let onSessionLost: ((code: string) => void) | null = null;

/** Register the single listener told whenever a request is refused because the session is gone. */
export function setSessionLostHandler(handler: ((code: string) => void) | null): void {
  onSessionLost = handler;
}

/** `crypto.randomUUID` only exists in secure contexts; plain-http LAN access needs the fallback. */
function randomId(prefix: string): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

let clientId: string | null = null;

/**
 * Per-tab identity shared by HTTP headers and the stream URL. Cached in memory so it stays
 * stable even when sessionStorage is unavailable.
 */
export function getClientId(): string {
  if (clientId) return clientId;
  try {
    clientId = window.sessionStorage.getItem(CLIENT_ID_KEY) || randomId("cli");
    window.sessionStorage.setItem(CLIENT_ID_KEY, clientId);
  } catch {
    clientId ??= randomId("cli");
  }
  return clientId;
}

function parseErrorDetail(body: unknown, status: number): ErrorDetail {
  if (body && typeof body === "object") {
    const obj = body as Record<string, unknown>;
    if (typeof obj.code === "string" && typeof obj.problem === "string") {
      return {
        code: obj.code,
        object: typeof obj.object === "string" ? obj.object : "系统",
        problem: obj.problem,
        next_step: typeof obj.next_step === "string" ? obj.next_step : "",
      };
    }
    if (obj.detail && typeof obj.detail === "object") {
      return parseErrorDetail(obj.detail, status);
    }
  }
  return {
    code: `HTTP_${status}`,
    object: "后端服务",
    problem: `请求失败 (HTTP ${status}).`,
    next_step: "请检查后端服务状态后重试.",
  };
}

interface HttpReply {
  ok: boolean;
  status: number;
  body: unknown;
}

/**
 * Resolves to null on network failure; HTTP error statuses are returned, not thrown. A 401 is also
 * reported to the session-lost listener, except for the auth calls that interpret their own 401.
 */
async function send(
  path: string,
  method: "GET" | "POST" | "PUT" | "DELETE",
  payload?: unknown,
  { reportSessionLost = true, headers: extraHeaders = {} }: { reportSessionLost?: boolean; headers?: Record<string, string> } = {},
): Promise<HttpReply | null> {
  const headers: Record<string, string> = { [CLIENT_ID_HEADER]: getClientId(), ...extraHeaders };
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    const reply = { ok: res.ok, status: res.status, body: await res.json().catch(() => null) };
    if (reply.status === 401 && reportSessionLost) onSessionLost?.(parseErrorDetail(reply.body, 401).code);
    return reply;
  } catch {
    return null;
  }
}

function toResult<T>(reply: HttpReply | null): ApiResult<T> {
  if (!reply) return { kind: "error", status: 0, detail: NETWORK_ERROR };
  if (!reply.ok) return { kind: "error", status: reply.status, detail: parseErrorDetail(reply.body, reply.status) };
  if (reply.body === null) return { kind: "error", status: reply.status, detail: INVALID_RESPONSE };
  return { kind: "ok", data: reply.body as T };
}

// -- Login session (auth.md §4.2) ------------------------------------------------------------------

/** Current session; its 401 means "not logged in" and is returned, not reported. */
export async function fetchSession(): Promise<ApiResult<SessionView>> {
  return toResult(await send("/auth/session", "GET", undefined, { reportSessionLost: false }));
}

/** Its 401 is a wrong account or password, not a lost session. */
export async function login(username: string, password: string): Promise<ApiResult<SessionView>> {
  return toResult(await send("/auth/login", "POST", { username, password }, { reportSessionLost: false }));
}

/** Idempotent; answers 204 without a body. */
export async function logout(): Promise<ApiResult<null>> {
  const reply = await send("/auth/logout", "POST");
  if (reply?.ok) return { kind: "ok", data: null };
  return toResult<null>(reply);
}

/** 「在此处操作」: take the account seat for this browser; the tab's client id lets the lease follow. */
export async function occupySeat(): Promise<ApiResult<SessionView>> {
  return toResult(await send("/auth/occupy", "POST"));
}

// -- State, lease and commands ----------------------------------------------------------------------

/** Generic JSON request against `/api/v1`; HTTP errors come back as `{kind: "error"}` with the ErrorDetail body. */
export async function apiRequest<T>(
  path: string,
  method: "GET" | "POST" | "PUT" | "DELETE" = "GET",
  payload?: unknown,
): Promise<ApiResult<T> & { body?: unknown }> {
  const reply = await send(path, method, payload);
  const result = toResult<T>(reply);
  return result.kind === "error" ? { ...result, body: reply?.body } : result;
}

export async function fetchSnapshot(): Promise<ApiResult<AppSnapshot>> {
  return toResult(await send("/state", "GET"));
}

export async function claimOperator(): Promise<ApiResult<OperatorView>> {
  return toResult(await send("/operator/claim", "POST"));
}

export async function postCommand(
  cmd: string,
  args: Record<string, unknown> = {},
  options: { confirmToken?: string; who?: string } = {},
): Promise<CommandCallResult> {
  const reply = await send(`/commands/${encodeURIComponent(cmd)}`, "POST", {
    command_id: randomId("cmd"),
    confirm_token: options.confirmToken ?? null,
    who: options.who ?? null,
    args,
  });
  const confirm = reply?.status === 409 ? (reply.body as ConfirmRequiredResponse | null) : null;
  if (confirm?.code === "confirm_required") return { kind: "confirm", prompt: confirm.confirm };
  return toResult(reply);
}

// -- B11 tasks (backend/docs/tasks.md §7.1) ----------------------------------------

export async function fetchMyTasks(): Promise<ApiResult<TaskListView>> {
  return toResult(await send("/tasks/mine", "GET"));
}

export async function fetchTaskDetail(taskId: string): Promise<ApiResult<TaskDetailView>> {
  return toResult(await send(`/tasks/${encodeURIComponent(taskId)}`, "GET"));
}

export async function requestTaskSync(): Promise<ApiResult<TaskSyncResultView>> {
  return toResult(await send("/tasks/sync", "POST"));
}

export async function retryTaskReport(reportId: string): Promise<ApiResult<TaskReportRetryView>> {
  return toResult(
    await send(`/tasks/reports/${encodeURIComponent(reportId)}/retry`, "POST", undefined, {
      headers: { "X-RP-Command-Id": randomId("cmd") },
    }),
  );
}
