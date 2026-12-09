import type {
  AppSnapshot,
  CommandReceipt,
  ConfirmPrompt,
  ConfirmRequiredResponse,
  ErrorDetail,
  OperatorView,
} from "./generated/ws-stream";

const CLIENT_ID_KEY = "rp_app_client_id";

export function getClientId(): string {
  try {
    const existing = window.sessionStorage.getItem(CLIENT_ID_KEY);
    if (existing) return existing;
    const fresh =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `cli_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    window.sessionStorage.setItem(CLIENT_ID_KEY, fresh);
    return fresh;
  } catch {
    return `cli_${Date.now().toString(36)}`;
  }
}

export function newCommandId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `cmd_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

export type CommandCallResult =
  | { kind: "ok"; receipt: CommandReceipt }
  | { kind: "confirm"; prompt: ConfirmPrompt }
  | { kind: "error"; detail: ErrorDetail; status: number };

function parseErrorDetail(body: unknown, fallbackStatus: number): ErrorDetail {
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
      return parseErrorDetail(obj.detail, fallbackStatus);
    }
  }
  return {
    code: `HTTP_${fallbackStatus}`,
    object: "后端服务",
    problem: `请求失败 (HTTP ${fallbackStatus}).`,
    next_step: "请检查后端服务状态后重试.",
  };
}

export async function fetchSnapshot(): Promise<AppSnapshot> {
  const res = await fetch("/api/v1/state", {
    headers: { "X-RP-Client-Id": getClientId() },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return (await res.json()) as AppSnapshot;
}

export async function claimOperator(): Promise<OperatorView> {
  const res = await fetch("/api/v1/operator/claim", {
    method: "POST",
    headers: { "X-RP-Client-Id": getClientId() },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return (await res.json()) as OperatorView;
}

export async function releaseOperator(): Promise<OperatorView> {
  const res = await fetch("/api/v1/operator/release", {
    method: "POST",
    headers: { "X-RP-Client-Id": getClientId() },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return (await res.json()) as OperatorView;
}

export async function postCommand(
  cmd: string,
  args: Record<string, unknown> = {},
  options: { confirmToken?: string; who?: string; commandId?: string } = {},
): Promise<CommandCallResult> {
  try {
    const res = await fetch(`/api/v1/commands/${encodeURIComponent(cmd)}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-RP-Client-Id": getClientId(),
      },
      body: JSON.stringify({
        command_id: options.commandId || newCommandId(),
        confirm_token: options.confirmToken ?? null,
        who: options.who ?? null,
        args,
      }),
    });
    const body = await res.json().catch(() => null);
    if (res.ok) {
      return { kind: "ok", receipt: body as CommandReceipt };
    }
    if (res.status === 409 && body && (body as ConfirmRequiredResponse).code === "confirm_required") {
      return { kind: "confirm", prompt: (body as ConfirmRequiredResponse).confirm };
    }
    return { kind: "error", detail: parseErrorDetail(body, res.status), status: res.status };
  } catch {
    return {
      kind: "error",
      status: 0,
      detail: {
        code: "NETWORK_ERROR",
        object: "后端连接",
        problem: "无法连接到本机后端服务.",
        next_step: "请确认后端已启动并刷新页面.",
      },
    };
  }
}
