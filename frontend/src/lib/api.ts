import type {
  IntakePayload,
  LimitsSnapshot,
  PlanData,
  ReportData,
  RunStatusData,
  RunSummary,
  SampleBrief
} from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const TOKEN_KEY = "fieldwork_access_token";

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  role: string;
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function clearStoredToken(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(TOKEN_KEY);
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {})
  };
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) },
    cache: "no-store"
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  async login(email: string, password: string) {
    const res = await req<{ access_token: string; token_type: string; user: AuthUser }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password })
    });
    if (typeof window !== "undefined") window.localStorage.setItem(TOKEN_KEY, res.access_token);
    return res;
  },
  me: () => req<AuthUser>("/api/auth/me"),
  getLimits: () => req<LimitsSnapshot>("/api/limits"),
  getConnectors: () =>
    req<{ connectors: { id: string; label: string; status: string; detail: string }[] }>("/api/connectors/status"),
  getSamples: () => req<SampleBrief[]>("/api/samples"),
  listRuns: () => req<RunSummary[]>("/api/runs"),
  submitIntake: (payload: IntakePayload) =>
    req<PlanData>("/api/intake", { method: "POST", body: JSON.stringify(payload) }),
  requestPlanChanges: (planId: string, feedback: string) =>
    req<PlanData>(`/api/plans/${planId}/request-changes`, {
      method: "POST",
      body: JSON.stringify({ feedback })
    }),
  resolveBenchmark: (planId: string, benchmarkUrl?: string) =>
    req<PlanData>(`/api/plans/${planId}/resolve-benchmark`, {
      method: "POST",
      body: JSON.stringify(benchmarkUrl ? { use_sample_benchmark: false, benchmark_url: benchmarkUrl } : { use_sample_benchmark: true })
    }),
  approvePlan: (
    planId: string,
    body: {
      scenario: "live" | "timeout" | "success" | "all_fail";
      no_peer_reply: boolean;
      speed: number;
      budget_cap_usd: number;
      overage_approved: boolean;
      reviewer: string;
      idempotency_key: string;
    }
  ) =>
    req<{ run_id: string; audit_mode: string; status: string; dispatch_mode?: string; idempotent_replay?: boolean }>(
      `/api/plans/${planId}/approve`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  submitHumanReview: (
    runId: string,
    decisions: { decision_id: string; resolution: "approve" | "exclude" | "accept_limitation"; note?: string }[],
    summaryNote: string
  ) =>
    req<{ run_id: string; status: string; report_locked: boolean }>(`/api/runs/${runId}/human-review`, {
      method: "POST",
      body: JSON.stringify({ decisions, summary_note: summaryNote })
    }),
  getRunStatus: (runId: string) => req<RunStatusData>(`/api/runs/${runId}`),
  getReport: (runId: string) => req<ReportData>(`/api/runs/${runId}/report`),
  reviewFinding: (runId: string, findingId: string, status: "reviewed" | "flagged" | "resolved") =>
    req<{ finding_id: string; review_status: string }>(
      `/api/runs/${runId}/findings/${findingId}/review`,
      { method: "POST", body: JSON.stringify({ status, author: "Reviewer" }) }
    ),
  addNote: (runId: string, itemLabel: string, noteText: string, stage = "report") =>
    req<{ id: string }>(`/api/runs/${runId}/notes`, {
      method: "POST",
      body: JSON.stringify({ stage, item_label: itemLabel, note_text: noteText, entry_type: "note", author: "Reviewer" })
    }),
  askChat: (runId: string, question: string) =>
    req<{ reply: { id: string; role: "assistant"; content: string; citations: { type: string; id: string; label: string }[]; created_at: string } }>(
      `/api/runs/${runId}/chat`,
      { method: "POST", body: JSON.stringify({ question }) }
    )
};
