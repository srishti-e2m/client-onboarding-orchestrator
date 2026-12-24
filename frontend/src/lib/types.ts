export type SampleKey = "A" | "B";
export type Screen = "intake" | "plan" | "progress" | "report";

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
  name: string;
  sample_key: SampleKey | null;
  target_url: string;
  objective: string;
  audience: string;
  market: string;
  comparison_url: string;
  social_post: string;
  social_destination: string;
  notes: string;
  scope_confirmed: boolean;
  budget_cap_usd?: number;
}

export interface SampleBrief {
  key: SampleKey;
  short_label: string;
  name: string;
  benchmark_label: string;
  intake: IntakePayload;
  plain_objective: string;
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
  version: number;
  client_mode: "sample" | "custom";
  objective_summary: string;
  specialists: SpecialistSpec[];
  approved_urls: { label: string; url: string; approved: boolean }[];
  approved_hosts: string[];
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
  error_code?: string | null;
  error_message?: string | null;
  segments?: { type: string; from: number; to: number; label: string }[];
  raw_observation?: Record<string, unknown> | null;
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

export interface RunStatusData {
  id: string;
  client_id: string;
  client_name: string;
  sample_key: SampleKey | null;
  plan_version: number;
  idempotency_key: string;
  scenario: "timeout" | "success";
  no_peer_reply: boolean;
  status: string;
  report_locked: boolean;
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
  idempotency_key: string;
  plan_version: number;
  client: {
    id: string;
    name: string;
    sample_key: SampleKey | null;
    objective: string;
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
