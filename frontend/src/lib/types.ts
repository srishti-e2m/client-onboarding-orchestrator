export type SampleKey = "A" | "B";
export type AuditMode = "demo" | "live";
export type Screen = "intake" | "plan" | "progress" | "report";

export interface AuthorizedSources {
  allow_live_crawl: boolean;
  ga4_sessions?: number | null;
  ga4_conversions?: number | null;
  conversion_label?: string;
  gsc_clicks?: number | null;
  gsc_impressions?: number | null;
  revenue_amount?: number | null;
  revenue_currency?: string;
  revenue_period?: string;
  social_reach?: number | null;
  ad_spend?: number | null;
  pagespeed_mobile_score?: number | null;
  data_source_note?: string;
}

export interface LimitsSnapshot {
  anti_loop: {
    max_retries_per_task: number;
    max_peer_questions_per_run: number;
    max_peer_hops: number;
    max_orchestrator_loops: number;
    max_escalation_attempts: number;
  };
  concurrency: {
    max_concurrent_workers: number;
    max_concurrent_runs: number;
    max_requests_per_minute: number;
    execution_mode: string;
  };
  timeouts_sec: {
    tool: number;
    model: number;
    peer: number;
    attempt: number;
    run_total: number;
  };
  budget_usd: {
    default_cap: number;
    max_per_run: number;
    retry_reserve: number;
  };
}

export interface IntakePayload {
  client_id?: string | null;
  name: string;
  audit_mode: AuditMode;
  sample_key: SampleKey | null;
  target_url: string;
  objective: string;
  audience: string;
  market: string;
  comparison_url: string;
  social_post: string;
  social_posts?: string[];
  social_destination: string;
  notes: string;
  scope_confirmed: boolean;
  budget_cap_usd?: number;
  authorized_sources: AuthorizedSources;
}

export interface SampleBrief {
  key: SampleKey;
  short_label: string;
  name: string;
  benchmark_label: string;
  intake: Omit<IntakePayload, "audit_mode" | "authorized_sources">;
  plain_objective: string;
}

export interface RunSummary {
  id: string;
  client_name: string;
  audit_mode: AuditMode;
  plan_version: number;
  status: string;
  report_locked: boolean;
  started_at: string;
}

export interface SpecialistSpec {
  id: string;
  name: string;
  role: string;
  tools: string;
  checks: string;
  question: string;
  expected_output: string;
  why: string;
}

export interface PlanData {
  id: string;
  client_id: string;
  client_name: string;
  sample_key: SampleKey | null;
  audit_mode: AuditMode;
  version: number;
  client_mode: string;
  status: string;
  planner_engine: string;
  revision_feedback: string | null;
  objective_summary: string;
  specialists: SpecialistSpec[];
  approved_urls: { label: string; url: string; approved: boolean }[];
  approved_hosts: string[];
  authorized_sources?: AuthorizedSources;
  benchmark_missing: boolean;
  estimated_cost_usd: number;
  budget_cap_usd: number;
  overage_approved: boolean;
  approved: boolean;
  approved_by: string | null;
  approved_at: string | null;
  limits: LimitsSnapshot;
}

export interface TaskItem {
  id?: string;
  specialist: string;
  status: string;
  attempts: number;
  max_attempts?: number;
  current_tool?: string;
  elapsed_sec: number;
  measured_duration_sec?: number | null;
  tool_calls?: { tool: string; status: string; duration_sec: number; error?: string }[];
  error_code?: string | null;
  error_message?: string | null;
  segments?: { type: string; from: number; to: number; label: string }[];
  raw_observation?: Record<string, unknown> | Record<string, unknown>[] | null;
}

export interface RunEvent {
  id: string;
  time_sec: number;
  actor: string;
  message: string;
  tag: string;
  evidence_codes?: string[];
  detail?: string | null;
}

export interface PeerRequestData {
  request_code: string;
  from_agent: string;
  to_agent: string;
  hop_number?: number;
  question: string;
  deadline_sec?: number;
  status: string;
  answer_text: string | null;
  evidence_code: string | null;
}

export interface ReviewDecisionPrompt {
  id: string;
  title: string;
  reason: string;
  options: ("approve" | "exclude" | "accept_limitation")[];
  status: string;
}

export interface VerificationSummary {
  engine: string;
  summary: string;
  conflicts: string[];
  caveats: string[];
  unavailable_metrics: string[];
  decision_needed: boolean;
  decision_prompts: ReviewDecisionPrompt[];
  human_reviewed_by?: string;
  human_note?: string;
}

export interface DataCoverageRow {
  metric: string;
  status: "measured" | "client_provided" | "simulated_demo" | "unavailable";
  value: string;
  source_needed: string;
}

export interface RunStatusData {
  id: string;
  client_id: string;
  client_name: string;
  audit_mode: AuditMode;
  sample_key: SampleKey | null;
  plan_version: number;
  idempotency_key: string;
  scenario: string;
  no_peer_reply: boolean;
  status: string;
  report_locked: boolean;
  review_required: boolean;
  review_decisions: ReviewDecisionPrompt[];
  verification: VerificationSummary | null;
  guardrails: {
    peer_questions_used: number;
    peer_hops_used: number;
    orchestrator_loops_used: number;
    max_workers_cap: number;
    late_writes_rejected: number;
  };
  tasks: TaskItem[];
  peer_request: PeerRequestData | null;
  events: RunEvent[];
  limits: LimitsSnapshot;
}

export interface EvidenceRecord {
  code: string;
  kind: string;
  kind_label: string;
  label: string;
  source_url: string | null;
  url_approved: boolean;
  page_section: string;
  captured_date: string;
  observation_text: string;
  arithmetic?: string | null;
  disclaimer: string;
  is_peer_context: boolean;
}

export interface FindingItem {
  id: string;
  group_key: string;
  normalized_url: string;
  issue_code: string;
  component: string;
  priority: "P1" | "P2" | "P3";
  priority_reason: string;
  title: string;
  observed_fact: string;
  business_relevance: string;
  proposed_next_step: string;
  owner: string;
  contributing_agents: string[];
  evidence_codes: string[];
  peer_context_code: string | null;
  is_merged: boolean;
  has_disagreement: boolean;
  disagreement_note: string | null;
  review_status: string;
}

export interface ChatCitation {
  type: string;
  id: string;
  label: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: ChatCitation[];
  created_at: string;
}

export interface ReviewEntry {
  id: string;
  finding_id: string | null;
  stage: string;
  item_label: string;
  author: string;
  entry_type: string;
  note_text: string;
  resolved: boolean;
  created_at: string;
}

export interface ReportData {
  id: string;
  run_id: string;
  audit_mode: AuditMode;
  idempotency_key: string;
  plan_version: number;
  client: {
    id: string;
    name: string;
    sample_key: SampleKey | null;
    objective: string;
    market: string;
    audience: string;
    approved_hosts: string[];
  };
  coverage_status: "completed" | "partial" | "failed";
  completion_count: number;
  total_count: number;
  raw_observation_count: number;
  action_count: number;
  limitations: { type: string; title: string; detail: string }[];
  merge_groups: {
    group_key: string;
    title: string;
    normalized_url: string;
    issue_code: string;
    component: string;
    evidence_codes: string[];
    peer_context_code: string | null;
    raw_observations: { agent_label: string; observed_fact: string; target_url: string; evidence_codes: string[] }[];
  }[];
  data_coverage: DataCoverageRow[];
  verification: VerificationSummary | null;
  metric: {
    id: string;
    title: string;
    subtitle: string;
    headline_pct: string;
    headline_formula: string;
    headline_caption: string;
    denominator_note: string;
    secondary_note?: string | null;
    steps: { label: string; count: number; pct: number }[];
  } | null;
  missing_metric_reason: string | null;
  summary_markdown: string;
  tasks: TaskItem[];
  peer_request: PeerRequestData | null;
  findings: FindingItem[];
  evidence: Record<string, EvidenceRecord>;
  reviews: ReviewEntry[];
  messages: ChatMessage[];
}
