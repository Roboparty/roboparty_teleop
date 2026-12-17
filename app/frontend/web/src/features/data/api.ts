import type { components } from "../../shared/api/generated/openapi";
import { apiRequest, type ApiResult } from "../../shared/api/http";

type S = components["schemas"];
export type ListView = S["RecordingListView"];
export type Row = S["RecordingSummaryView"];
export type Detail = S["RecordingDetailView"];
export type DerivedRow = S["DerivedRowView"];
export type Action = S["DataActionView"];
export type RowJob = S["RowJobView"];
export type ProgressCell = S["ProgressCellView"];
export type Notice = S["NoticeView"];
export type Qc = S["QcWorkspaceView"];
export type ReplayView = S["ReplayView"];
export type Job = S["JobView"];
export type Plan = S["CleanupPlanView"];
export type Scope = S["CleanupScopeView"];
export type CommandResult = S["DataCommandResult"];

export interface DataError {
  code: string;
  object: string;
  problem: string;
  next_step: string;
  fields?: Record<string, string> | null;
  skipped?: { session_id: string; reason: string }[] | null;
}

export type Result<T> = { ok: true; data: T } | { ok: false; error: DataError; status: number };

export type Tab = "pending" | "all" | "abnormal";
export type Sub = "transfer" | "qc" | "deferred" | "cleanup";
export type Loc = "all" | "local" | "remote";
export interface ListParams {
  tab: Tab;
  subfilter: Sub | null;
  location: Loc;
  batch: string;
  q: string;
}

async function call<T>(path: string, method: "GET" | "POST" | "PUT" | "DELETE" = "GET", payload?: unknown): Promise<Result<T>> {
  const res: ApiResult<T> & { body?: unknown } = await apiRequest<T>(path, method, payload);
  if (res.kind === "ok") return { ok: true, data: res.data };
  const body = res.body && typeof res.body === "object" ? (res.body as Partial<DataError>) : {};
  return { ok: false, status: res.status, error: { ...res.detail, fields: body.fields ?? null, skipped: body.skipped ?? null } };
}

const enc = encodeURIComponent;

export function query(p: Partial<ListParams>, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams();
  if (p.tab) q.set("tab", p.tab);
  if (p.subfilter) q.set("subfilter", p.subfilter);
  if (p.location && p.location !== "all") q.set("location", p.location);
  if (p.batch) q.set("batch", p.batch);
  if (p.q) q.set("q", p.q);
  for (const [k, v] of Object.entries(extra)) q.set(k, v);
  return q.toString();
}

export const dataApi = {
  list: (p: ListParams, refresh = false) => call<ListView>(`/recordings?${query(p, refresh ? { refresh: "1" } : {})}`),
  detail: (id: string) => call<Detail>(`/recordings/${enc(id)}`),
  qc: (id: string) => call<Qc>(`/recordings/${enc(id)}/qc`),
  supplement: (id: string, body: { outcome: string; wearer: string; note: string }) =>
    call<CommandResult>(`/recordings/${enc(id)}/acceptance`, "POST", body),
  archive: (id: string, body: { confirmed: boolean; operator: string; location: string }) =>
    call<CommandResult>(`/recordings/${enc(id)}/archive`, "POST", body),
  redo: (id: string) => call<CommandResult>(`/recordings/${enc(id)}/redo`, "POST", {}),
  qcAck: (id: string, key: string, acked: boolean) =>
    call<CommandResult>(`/recordings/${enc(id)}/qc/warnings/${enc(key)}`, "POST", { acked }),
  qcL3: (id: string, body: { key?: string; checked?: boolean; all?: string[] }) =>
    call<CommandResult>(`/recordings/${enc(id)}/qc/checks`, "POST", body),
  qcSave: (id: string, body: { conclusion: string | null; reason: string; ranges: string; operator: string }) =>
    call<CommandResult>(`/recordings/${enc(id)}/qc`, "PUT", body),
  replayOpen: (id: string) => call<ReplayView>(`/recordings/${enc(id)}/replay/open`, "POST", {}),
  replayHeartbeat: (id: string) => call<CommandResult>(`/recordings/${enc(id)}/replay/heartbeat`, "POST", {}),
  replayClose: (id: string) => call<CommandResult>(`/recordings/${enc(id)}/replay`, "DELETE"),
  createJob: (kind: "transfer" | "replay_build" | "smooth", targets: string[], options: Record<string, unknown> = {}) =>
    call<CommandResult>("/jobs", "POST", { kind, targets, options }),
  job: (id: string) => call<Job>(`/jobs/${enc(id)}`),
  cancelRecordingJob: (id: string) => call<CommandResult>(`/recordings/${enc(id)}/job/cancel`, "POST", {}),
  retryNotice: (id: string) => call<CommandResult>(`/notices/${enc(id)}/retry`, "POST", {}),
  dismissNotice: (id: string) => call<CommandResult>(`/notices/${enc(id)}`, "DELETE"),
  cleanupScopes: (targets: string[], derived: string[] = []) => call<Scope[]>("/cleanup/scopes", "POST", { targets, derived }),
  cleanupPlan: (scope: string, targets: string[]) => call<Plan>("/cleanup/plans", "POST", { scope, targets }),
  cleanupExecute: (planId: string, ackRisks: string[], confirmText: string) =>
    call<CommandResult>(`/cleanup/plans/${enc(planId)}/execute`, "POST", { ack_risks: ackRisks, confirm_text: confirmText }),
};

export const exportUrl = (p: ListParams) => `/api/v1/exports/sheet.csv?${query({ ...p })}`;

/** ErrorDetail → "对象: 问题. 下一步". */
export function errText(e: DataError): string {
  const head = e.object && e.object !== "当前窗口" && e.object !== "操作端" ? `${e.object}: ` : "";
  const next = e.next_step && e.next_step !== "—" ? `. ${e.next_step}` : "";
  return `${head}${e.problem}${next}`;
}

/** Field-level errors from a 400 validation, else the whole message under `form`. */
export const fieldErrors = (e: DataError): Record<string, string> => e.fields ?? { form: errText(e) };
