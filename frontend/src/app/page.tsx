"use client";

import React, { useCallback, useEffect, useState } from "react";
import { ArchitectureDrawer } from "@/components/ArchitectureDrawer";
import { EvidenceDrawer } from "@/components/EvidenceDrawer";
import { LoginScreen } from "@/components/LoginScreen";
import { ReportView } from "@/components/ReportView";
import { api, clearStoredToken, getStoredToken, type AuthUser } from "@/lib/api";
import type {
  AuditMode,
  AuthorizedSources,
  EvidenceRecord,
  IntakePayload,
  LimitsSnapshot,
  PlanData,
  ReportData,
  RunStatusData,
  RunSummary,
  SampleBrief,
  Screen
} from "@/lib/types";

const DEFAULT_AUTH: AuthorizedSources = {
  allow_live_crawl: true,
  ga4_sessions: null,
  ga4_conversions: null,
  conversion_label: "conversions",
  gsc_clicks: null,
  gsc_impressions: null,
  revenue_amount: null,
  revenue_currency: "INR",
  revenue_period: "",
  social_reach: null,
  ad_spend: null,
  pagespeed_mobile_score: null,
  data_source_note: ""
};

export default function HomePage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [screen, setScreen] = useState<Screen>("intake");
  const [auditMode, setAuditMode] = useState<AuditMode>("live");
  const [samples, setSamples] = useState<SampleBrief[]>([]);
  const [recentRuns, setRecentRuns] = useState<RunSummary[]>([]);
  const [limits, setLimits] = useState<LimitsSnapshot | null>(null);
  const [selectedKey, setSelectedKey] = useState<"A" | "B" | null>("A");
  const [intake, setIntake] = useState<IntakePayload>({
    name: "",
    audit_mode: "live",
    sample_key: null,
    target_url: "",
    objective: "",
    audience: "",
    market: "",
    comparison_url: "",
    social_post: "",
    social_destination: "",
    notes: "",
    scope_confirmed: false,
    budget_cap_usd: 0.5,
    authorized_sources: { ...DEFAULT_AUTH }
  });
  const [plan, setPlan] = useState<PlanData | null>(null);
  const [changeFeedback, setChangeFeedback] = useState("");
  const [customBenchmarkUrl, setCustomBenchmarkUrl] = useState("");
  const [runStatus, setRunStatus] = useState<RunStatusData | null>(null);
  const [report, setReport] = useState<ReportData | null>(null);
  const [pollError, setPollError] = useState(false);

  const [reviewChoices, setReviewChoices] = useState<Record<string, "approve" | "exclude" | "accept_limitation">>({});
  const [reviewNote, setReviewNote] = useState("");

  const [scenario, setScenario] = useState<"live" | "timeout" | "success" | "all_fail">("timeout");
  const [noPeerReply, setNoPeerReply] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [budgetCap, setBudgetCap] = useState(0.5);
  const [overageApproved, setOverageApproved] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [archOpen, setArchOpen] = useState(false);
  const [activeEvidence, setActiveEvidence] = useState<EvidenceRecord | null>(null);

  useEffect(() => {
    let alive = true;
    const token = getStoredToken();
    const boot = token
      ? api.me().then((u) => { if (alive) setUser(u); }).catch(() => clearStoredToken())
      : Promise.resolve();
    boot.finally(() => { if (alive) setAuthChecked(true); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!user) return;
    let alive = true;
    setLoading(true);
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const savedRunId = params?.get("run");

    Promise.all([api.getSamples(), api.getLimits(), api.listRuns().catch(() => [])])
      .then(async ([s, lim, runs]) => {
        if (!alive) return;
        setSamples(s);
        setLimits(lim);
        setRecentRuns(runs);
        const def = s.find((x) => x.key === "A") || s[0];
        if (def) {
          setSelectedKey(def.key);
          setIntake({
            ...def.intake,
            audit_mode: "live",
            budget_cap_usd: 0.5,
            authorized_sources: { ...DEFAULT_AUTH }
          });
        }
        if (savedRunId) {
          try {
            const st = await api.getRunStatus(savedRunId);
            if (!alive) return;
            setRunStatus(st);
            if (st.report_locked) {
              setReport(await api.getReport(savedRunId));
              setScreen("report");
            } else {
              setScreen("progress");
            }
          } catch {
            if (typeof window !== "undefined") window.history.replaceState({}, "", window.location.pathname);
          }
        }
      })
      .catch((e) => alive && setError(e instanceof Error ? e.message : "Could not connect to backend API."))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
  }, [user]);

  const refreshReport = useCallback(async (runId: string) => {
    const r = await api.getReport(runId);
    setReport(r);
  }, []);

  // Poll every 2s while active (shows reconnecting banner on transient errors!)
  useEffect(() => {
    if (!runStatus || runStatus.report_locked || runStatus.status === "needs_review") return;
    const id = setInterval(async () => {
      try {
        const s = await api.getRunStatus(runStatus.id);
        setPollError(false);
        setRunStatus(s);
        if (s.report_locked) {
          await refreshReport(s.id);
          setScreen("report");
          api.listRuns().then(setRecentRuns).catch(() => {});
        }
      } catch {
        setPollError(true);
      }
    }, 2000);
    return () => clearInterval(id);
  }, [runStatus, refreshReport]);

  function loadMode(mode: AuditMode, sampleKey: "A" | "B" | null = "A") {
    setAuditMode(mode);
    setSelectedKey(sampleKey);
    setPlan(null);
    setRunStatus(null);
    setReport(null);
    setError(null);
    if (mode === "live" && sampleKey === null) {
      setIntake({
        name: "",
        audit_mode: "live",
        sample_key: null,
        target_url: "",
        objective: "",
        audience: "",
        market: "",
        comparison_url: "",
        social_post: "",
        social_destination: "",
        notes: "",
        scope_confirmed: false,
        budget_cap_usd: 0.5,
        authorized_sources: { ...DEFAULT_AUTH }
      });
    } else {
      const s = samples.find((x) => x.key === (sampleKey || "A")) || samples[0];
      if (s) {
        setIntake({
          ...s.intake,
          audit_mode: mode,
          budget_cap_usd: 0.5,
          authorized_sources: { ...DEFAULT_AUTH }
        });
      }
    }
  }

  async function openExistingRun(runId: string) {
    setBusy(true);
    setError(null);
    try {
      const st = await api.getRunStatus(runId);
      setRunStatus(st);
      if (typeof window !== "undefined") window.history.replaceState({}, "", `${window.location.pathname}?run=${encodeURIComponent(runId)}`);
      if (st.report_locked) {
        setReport(await api.getReport(runId));
        setScreen("report");
      } else {
        setScreen("progress");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load run.");
    } finally {
      setBusy(false);
    }
  }

  async function handleGeneratePlan(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const posts = intake.social_post.split("\n").map((p) => p.trim()).filter(Boolean);
      const p = await api.submitIntake({
        ...intake,
        client_id: plan?.client_id || null,
        audit_mode: auditMode,
        social_post: posts[0] || "",
        social_posts: posts,
        social_destination: intake.social_destination || intake.target_url,
        budget_cap_usd: budgetCap
      });
      setPlan(p);
      setOverageApproved(false);
      setScreen("plan");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate plan.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRequestChanges() {
    if (!plan || !changeFeedback.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const revised = await api.requestPlanChanges(plan.id, changeFeedback.trim());
      setPlan(revised);
      setChangeFeedback("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revise plan.");
    } finally {
      setBusy(false);
    }
  }

  async function handleApprove() {
    if (!plan || busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.approvePlan(plan.id, {
        scenario: plan.audit_mode === "live" ? "live" : scenario,
        no_peer_reply: noPeerReply,
        speed,
        budget_cap_usd: budgetCap,
        overage_approved: overageApproved,
        reviewer: user?.full_name || "Reviewer",
        idempotency_key: `appr-${plan.id}-v${plan.version}`
      });
      const s = await api.getRunStatus(res.run_id);
      setRunStatus(s);
      if (typeof window !== "undefined") window.history.replaceState({}, "", `${window.location.pathname}?run=${encodeURIComponent(res.run_id)}`);
      setScreen("progress");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval blocked.");
    } finally {
      setBusy(false);
    }
  }

  async function handleHumanReviewSubmit() {
    if (!runStatus || busy) return;
    setBusy(true);
    setError(null);
    try {
      const decisions = (runStatus.review_decisions || []).map((p) => ({
        decision_id: p.id,
        resolution: reviewChoices[p.id] || p.options[0] || "accept_limitation",
        note: reviewNote
      }));
      await api.submitHumanReview(runStatus.id, decisions, reviewNote);
      const st = await api.getRunStatus(runStatus.id);
      setRunStatus(st);
      if (st.report_locked) {
        await refreshReport(st.id);
        setScreen("report");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not complete human review.");
    } finally {
      setBusy(false);
    }
  }

  function resetAll() {
    setPlan(null);
    setRunStatus(null);
    setReport(null);
    setError(null);
    setPollError(false);
    setOverageApproved(false);
    setChangeFeedback("");
    if (typeof window !== "undefined") window.history.replaceState({}, "", window.location.pathname);
    loadMode(auditMode, selectedKey);
    setScreen("intake");
  }

  function parseOptNum(val: string): number | null {
    if (!val.trim()) return null;
    const n = Number(val);
    return Number.isFinite(n) && n >= 0 ? n : null;
  }

  const isReadOnly = user?.role === "reviewer";
  const overBudget = plan ? budgetCap < plan.estimated_cost_usd : false;
  const canApprove = Boolean(
    !isReadOnly &&
    plan &&
    !plan.approved &&
    (plan.audit_mode === "live" || !plan.benchmark_missing) &&
    (!overBudget || overageApproved)
  );

  if (!authChecked) {
    return <main className="container"><div className="card card-pad">Checking session…</div></main>;
  }
  if (!user) {
    return <LoginScreen onSignedIn={(u) => setUser(u)} />;
  }

  return (
    <>
      <header className="topbar no-print">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">F</div>
            <div>
              <span className="brand-name">Fieldwork</span>
              <span className="brand-tag">Client onboarding studio</span>
            </div>
          </div>

          <nav className="stepper" aria-label="Audit workflow">
            <button type="button" className={`step-btn ${screen === "intake" ? "active" : ""}`} onClick={() => setScreen("intake")}>1. Intake</button>
            <button type="button" className={`step-btn ${screen === "plan" ? "active" : ""}`} disabled={!plan} onClick={() => setScreen("plan")}>2. Plan</button>
            <button type="button" className={`step-btn ${screen === "progress" ? "active" : ""}`} disabled={!runStatus} onClick={() => setScreen("progress")}>3. Progress</button>
            <button type="button" className={`step-btn ${screen === "report" ? "active" : ""}`} disabled={!report} onClick={() => setScreen("report")}>4. Report</button>
          </nav>

          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <span className="pill">{user.full_name} ({user.role})</span>
            <button type="button" className="btn btn-sm" onClick={() => setArchOpen(true)}>Architecture &amp; limits</button>
            <button type="button" className="btn btn-sm" onClick={resetAll}>Reset</button>
            <button type="button" className="btn btn-sm" onClick={() => { clearStoredToken(); setUser(null); resetAll(); }}>Sign out</button>
          </div>
        </div>
      </header>

      <main className="container">
        {isReadOnly && (
          <div className="banner banner-amber small" style={{ marginBottom: 14 }}>
            <strong>Read-only reviewer session:</strong> You can inspect past audits, reports, and chat. Sign in as Account Manager to create or approve new audits.
          </div>
        )}
        {error && <div className="banner banner-red" role="alert" style={{ marginBottom: 16 }}><strong>Heads up:</strong> {error}</div>}
        {pollError && <div className="banner banner-amber small" style={{ marginBottom: 16 }}><strong>Connection blip:</strong> Reconnecting to backend API… progress is safe in PostgreSQL.</div>}

        {loading && (
          <div className="card card-pad stack-8">
            <div className="strong">Loading onboarding studio…</div>
            <div className="small muted">Fetching seeded client briefs, run history, and enforced safety limits.</div>
          </div>
        )}

        {!loading && screen === "intake" && (
          <div className="stack-16">
            <div className="hero-line">
              <div className="eyebrow">New client onboarding · Live or Demo</div>
              <h1 className="display-title">Accept any business. Gather real proof.</h1>
              <p className="page-sub">
                Choose <strong>Live Audit</strong> to inspect any public HTTPS website with fresh evidence, or <strong>Demo Simulation</strong> for the curated mentor walkthrough.
              </p>
            </div>

            {/* Mode Toggle */}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <button type="button" className={`btn btn-sm ${auditMode === "live" ? "btn-primary" : ""}`} onClick={() => loadMode("live", null)}>
                Live audit (any business)
              </button>
              <button type="button" className={`btn btn-sm ${auditMode === "demo" ? "btn-primary" : ""}`} onClick={() => loadMode("demo", "A")}>
                Demo simulation (sample data)
              </button>
              <span className="tiny muted">
                {auditMode === "live"
                  ? "Zero sample data loaded. Blank business metrics are reported honestly as unavailable."
                  : "Deterministic walkthrough using curated reference notes (24 Dec 2026) and synthetic funnels."}
              </span>
            </div>

            {/* Quick sample loaders */}
            <div className="sample-grid">
              {samples.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  className={`sample-card ${selectedKey === s.key ? "active" : ""}`}
                  onClick={() => loadMode(auditMode, s.key)}
                >
                  <div className="mono-badge" style={{ background: s.key === "B" ? "var(--terra)" : "var(--teal)" }}>
                    {s.key === "B" ? "BT" : "TW"}
                  </div>
                  <div>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                      <strong style={{ fontSize: 15 }}>{s.name}</strong>
                      <span className={`pill ${auditMode === "live" ? "pill-green" : "pill-amber"}`}>
                        {auditMode === "live" ? "Live target" : s.short_label}
                      </span>
                    </div>
                    <div className="small ink-2" style={{ marginTop: 4 }}>{s.intake.objective}</div>
                  </div>
                </button>
              ))}
            </div>

            <form className="card card-pad stack-16" onSubmit={handleGeneratePlan}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="f_name">Business / client name</label>
                  <input id="f_name" value={intake.name} placeholder="e.g. Acme Roasters" onChange={(e) => setIntake({ ...intake, name: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_market">Market / geography</label>
                  <input id="f_market" value={intake.market} placeholder="e.g. India, London, Ahmedabad" onChange={(e) => setIntake({ ...intake, market: e.target.value })} required />
                </div>
                <div className="field full">
                  <label htmlFor="f_url">Primary website URL (public HTTPS)</label>
                  <input id="f_url" type="url" value={intake.target_url} placeholder="https://example.com" onChange={(e) => setIntake({ ...intake, target_url: e.target.value })} required />
                </div>
                <div className="field full">
                  <label htmlFor="f_obj">Business objective</label>
                  <textarea id="f_obj" rows={2} value={intake.objective} placeholder="What should this onboarding audit help improve?" onChange={(e) => setIntake({ ...intake, objective: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_aud">Target audience</label>
                  <input id="f_aud" value={intake.audience} placeholder="e.g. First-time mobile shoppers" onChange={(e) => setIntake({ ...intake, audience: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_comp">Competitor benchmark URL (optional HTTPS)</label>
                  <input id="f_comp" type="url" value={intake.comparison_url} placeholder="https://competitor.com" onChange={(e) => setIntake({ ...intake, comparison_url: e.target.value })} />
                </div>
                <div className="field full">
                  <label htmlFor="f_post">Supplied social post(s) — one per line (optional)</label>
                  <textarea id="f_post" rows={2} value={intake.social_post} placeholder="Paste 1 or more social posts to analyse copy & CTA clarity" onChange={(e) => setIntake({ ...intake, social_post: e.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="f_sdest">Social destination URL (optional HTTPS)</label>
                  <input id="f_sdest" type="url" value={intake.social_destination} placeholder="Defaults to primary website URL" onChange={(e) => setIntake({ ...intake, social_destination: e.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="f_notes">Additional focus / notes</label>
                  <input id="f_notes" value={intake.notes} placeholder="e.g. Focus on mobile checkout friction" onChange={(e) => setIntake({ ...intake, notes: e.target.value })} />
                </div>
              </div>

              {/* Optional Authorized Metrics */}
              <details className="inset">
                <summary className="small strong" style={{ cursor: "pointer" }}>
                  Optional authorized business data (GA4, GSC, Revenue, Reach, Ads)
                </summary>
                <div className="tiny muted" style={{ margin: "6px 0 12px" }}>
                  Leave blank if not authorized — blank figures are reported honestly as unavailable (never invented).
                </div>
                <div className="form-grid">
                  <div className="field">
                    <label>GA4 Sessions</label>
                    <input type="number" min={0} placeholder="e.g. 12000" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, ga4_sessions: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>GA4 Conversions</label>
                    <input type="number" min={0} placeholder="e.g. 420" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, ga4_conversions: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>Revenue (amount)</label>
                    <input type="number" min={0} placeholder="e.g. 850000" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, revenue_amount: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>Ad Spend (amount)</label>
                    <input type="number" min={0} placeholder="e.g. 120000" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, ad_spend: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>GSC Clicks</label>
                    <input type="number" min={0} placeholder="e.g. 3400" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, gsc_clicks: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>GSC Impressions</label>
                    <input type="number" min={0} placeholder="e.g. 68000" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, gsc_impressions: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>Social Reach</label>
                    <input type="number" min={0} placeholder="e.g. 45000" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, social_reach: parseOptNum(e.target.value) } })} />
                  </div>
                  <div className="field">
                    <label>PageSpeed Mobile (0–100)</label>
                    <input type="number" min={0} max={100} placeholder="e.g. 68" onChange={(e) => setIntake({ ...intake, authorized_sources: { ...intake.authorized_sources, pagespeed_mobile_score: parseOptNum(e.target.value) } })} />
                  </div>
                </div>
              </details>

              <label style={{ display: "flex", gap: 9, alignItems: "flex-start", fontSize: 13, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={intake.scope_confirmed}
                  onChange={(e) => setIntake({ ...intake, scope_confirmed: e.target.checked })}
                  style={{ marginTop: 3, accentColor: "var(--teal)" }}
                />
                <span>I confirm authorization to inspect these public HTTPS sources read-only. Private credentials and unauthorized APIs are excluded.</span>
              </label>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="submit" className="btn btn-primary" disabled={busy || isReadOnly}>
                  {busy ? "Building tailored plan…" : "Generate plan →"}
                </button>
              </div>
            </form>

            {/* Audit History */}
            {recentRuns.length > 0 && (
              <div className="card card-pad stack-8">
                <h2 className="card-title">Recent audits (stored in PostgreSQL)</h2>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {recentRuns.slice(0, 6).map((r) => (
                    <button key={r.id} type="button" className="btn btn-sm" onClick={() => openExistingRun(r.id)}>
                      {r.client_name} · {r.audit_mode.toUpperCase()} · {r.status}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {!loading && screen === "plan" && plan && (
          <div className="stack-16">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div className="eyebrow" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <span>Plan v{plan.version} · {plan.status.replace(/_/g, " ")}</span>
                  <span className={`pill ${plan.audit_mode === "live" ? "pill-green" : "pill-amber"}`}>
                    {plan.audit_mode === "live" ? "Live Audit" : "Demo Simulation"}
                  </span>
                  <span className="pill">{plan.planner_engine === "llm" ? "LLM Planner" : "Deterministic Planner"}</span>
                </div>
                <h1 className="display-title">{plan.client_name}</h1>
                <p className="page-sub">{plan.objective_summary}</p>
                {plan.revision_feedback && (
                  <div className="tiny" style={{ color: "var(--teal)", marginTop: 4 }}>
                    Revised for feedback: &ldquo;{plan.revision_feedback}&rdquo;
                  </div>
                )}
              </div>
              <button type="button" className="btn btn-sm" onClick={() => setScreen("intake")}>Edit intake</button>
            </div>

            {plan.benchmark_missing && (
              <div className="banner banner-amber stack-8">
                <div><strong>Competitor benchmark missing:</strong> Provide an approved HTTPS competitor URL below (or proceed in Live mode and mark Competitors unavailable).</div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <input
                    type="url"
                    value={customBenchmarkUrl}
                    onChange={(e) => setCustomBenchmarkUrl(e.target.value)}
                    placeholder="https://competitor.com"
                    style={{ flex: 1, minWidth: 220, padding: "7px 10px", borderRadius: 7, border: "1px solid var(--border-strong)" }}
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-terra"
                    disabled={isReadOnly}
                    onClick={async () => {
                      try {
                        setPlan(await api.resolveBenchmark(plan.id, customBenchmarkUrl || undefined));
                      } catch (e) {
                        setError(e instanceof Error ? e.message : "Invalid benchmark URL");
                      }
                    }}
                  >
                    Add benchmark
                  </button>
                </div>
              </div>
            )}

            <div className="grid-2">
              <div className="card">
                <div className="card-head">
                  <h2 className="card-title">Tailored specialist plan</h2>
                  <span className="tiny mono muted">Hosts: {plan.approved_hosts.join(", ")}</span>
                </div>
                {plan.specialists.map((s) => (
                  <div key={s.id} style={{ padding: "14px 20px", borderBottom: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                      <strong>{s.name} · <span className="muted" style={{ fontWeight: 500 }}>{s.role}</span></strong>
                      <span className="tiny mono muted">{s.tools}</span>
                    </div>
                    <div className="small ink-2" style={{ marginTop: 4 }}>{s.checks}</div>
                    <div className="small" style={{ marginTop: 6, padding: "6px 10px", background: "var(--inset)", borderLeft: "2px solid var(--teal)", borderRadius: "0 6px 6px 0" }}>
                      <strong>Audit question:</strong> {s.question}
                    </div>
                  </div>
                ))}
              </div>

              <div className="stack-16">
                <div className="card card-pad stack-12">
                  <h2 className="card-title">Human approval</h2>
                  {plan.audit_mode === "demo" ? (
                    <>
                      <label className="small" style={{ display: "flex", gap: 8 }}><input type="radio" name="scen" checked={scenario === "timeout"} onChange={() => setScenario("timeout")} /><span><strong>Force Social timeout twice</strong> (partial 3/4)</span></label>
                      <label className="small" style={{ display: "flex", gap: 8 }}><input type="radio" name="scen" checked={scenario === "success"} onChange={() => setScenario("success")} /><span><strong>All succeed</strong> (full 4/4)</span></label>
                      <label className="small" style={{ display: "flex", gap: 8 }}><input type="radio" name="scen" checked={scenario === "all_fail"} onChange={() => setScenario("all_fail")} /><span><strong>All 4 fail</strong> (verify failed audit screen)</span></label>
                      <label className="small" style={{ display: "flex", gap: 8 }}><input type="checkbox" checked={noPeerReply} onChange={(e) => setNoPeerReply(e.target.checked)} /><span>Suppress peer reply</span></label>
                      <div className="small" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                        <span>Speed:</span>
                        {[1, 2].map((sp) => (
                          <button key={sp} type="button" className={`btn btn-sm ${speed === sp ? "btn-primary" : ""}`} onClick={() => setSpeed(sp)}>{sp}×</button>
                        ))}
                      </div>
                    </>
                  ) : (
                    <div className="inset small ink-2">
                      <strong>Live execution:</strong> Fetches approved HTTPS pages read-only, runs real SEO/DOM/Social/Competitor checks, enforces independent timeouts &amp; retries, and measures actual wall-clock time.
                    </div>
                  )}

                  <div className="inset small stack-8">
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>Estimated cost: <strong className="mono">${plan.estimated_cost_usd.toFixed(2)}</strong></span>
                      <span>Cap: <strong className="mono">${budgetCap.toFixed(2)}</strong></span>
                    </div>
                    <div style={{ display: "flex", gap: 6 }}>
                      <button type="button" className="btn btn-sm" onClick={() => { setBudgetCap(0.3); setOverageApproved(false); }}>Try $0.30 cap</button>
                      <button type="button" className="btn btn-sm" onClick={() => { setBudgetCap(0.5); setOverageApproved(false); }}>Reset $0.50</button>
                    </div>
                    {overBudget && (
                      <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--amber)", fontWeight: 600 }}>
                        <input type="checkbox" checked={overageApproved} onChange={(e) => setOverageApproved(e.target.checked)} />
                        Approve simulated overage
                      </label>
                    )}
                  </div>
                  <button type="button" className="btn btn-primary" disabled={!canApprove || busy} onClick={handleApprove}>
                    {busy ? "Queueing run…" : "Approve & run"}
                  </button>
                </div>

                {/* Request Changes Loop */}
                {!plan.approved && !isReadOnly && (
                  <div className="card card-pad stack-8">
                    <h3 className="card-title">Request plan changes (creates v{plan.version + 1})</h3>
                    <textarea
                      rows={2}
                      value={changeFeedback}
                      onChange={(e) => setChangeFeedback(e.target.value)}
                      placeholder="e.g. Focus more heavily on mobile checkout links and canonical tags."
                      style={{ width: "100%", padding: 8, borderRadius: 7, border: "1px solid var(--border-strong)" }}
                    />
                    <button type="button" className="btn btn-sm" disabled={busy || !changeFeedback.trim()} onClick={handleRequestChanges}>
                      Request changes → regenerate plan
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {!loading && screen === "progress" && runStatus && (
          <div className="stack-16">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div className="eyebrow">{runStatus.audit_mode.toUpperCase()} RUN · {runStatus.id} · Plan v{runStatus.plan_version}</div>
                <h1 className="display-title">{runStatus.client_name}</h1>
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span className={`pill ${runStatus.status === "needs_review" ? "pill-amber" : runStatus.status === "failed" ? "pill-red" : "pill-teal"}`}>
                  {runStatus.status.replace(/_/g, " ")}
                </span>
                {runStatus.report_locked && (
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => setScreen("report")}>Open report →</button>
                )}
              </div>
            </div>

            {/* Human Review Gate when Verification detects decisions needed! */}
            {runStatus.status === "needs_review" && (
              <div className="card card-pad stack-12" style={{ borderLeft: "4px solid var(--amber)", background: "var(--amber-soft)" }}>
                <div>
                  <div className="eyebrow">Decision needed before publishing</div>
                  <h2 className="card-title">Human review required</h2>
                  <div className="small ink-2">{runStatus.verification?.summary}</div>
                </div>
                {(runStatus.review_decisions || []).map((d) => (
                  <div key={d.id} className="card card-pad stack-8">
                    <strong>{d.title}</strong>
                    <div className="small ink-2">{d.reason}</div>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      {d.options.map((opt) => (
                        <button
                          key={opt}
                          type="button"
                          className={`btn btn-sm ${(reviewChoices[d.id] || d.options[0]) === opt ? "btn-primary" : ""}`}
                          onClick={() => setReviewChoices({ ...reviewChoices, [d.id]: opt })}
                        >
                          {opt.replace(/_/g, " ")}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
                <input
                  type="text"
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  placeholder="Optional reviewer note recorded on final report…"
                  style={{ padding: "8px 10px", borderRadius: 7, border: "1px solid var(--border-strong)", background: "#fff" }}
                />
                <button type="button" className="btn btn-primary" disabled={busy || isReadOnly} onClick={handleHumanReviewSubmit}>
                  {busy ? "Finalizing report…" : "Confirm decisions & generate final report →"}
                </button>
              </div>
            )}

            <div className="grid-2">
              <div className="card card-pad stack-12">
                <h2 className="card-title">Parallel specialist lanes (measured durations)</h2>
                {runStatus.tasks.map((t) => {
                  const dur = t.measured_duration_sec ?? t.elapsed_sec;
                  return (
                    <div key={t.specialist} className="stack-8">
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5 }}>
                        <strong style={{ textTransform: "capitalize" }}>{t.specialist}</strong>
                        <span className="mono muted">{t.status} · {dur ? `${dur.toFixed(2)}s` : "running"} · Attempt {t.attempts}/{t.max_attempts || 2}</span>
                      </div>
                      <div className="track">
                        {(t.segments || []).map((seg, i) => {
                          const maxAxis = Math.max(10, ...runStatus.tasks.flatMap((x) => (x.segments || []).map((s) => s.to || 0)));
                          const left = (seg.from / maxAxis) * 100;
                          const width = Math.max(10, ((seg.to - seg.from || 1.5) / maxAxis) * 100);
                          const cls = seg.type === "done" ? "bar-ok" : seg.type === "timeout" ? "bar-fail" : "bar-run";
                          return <div key={i} className={`bar ${cls}`} style={{ left: `${left}%`, width: `${Math.min(100 - left, width)}%` }}>{seg.label}</div>;
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="card card-pad stack-8">
                <h2 className="card-title">Orchestrator activity log</h2>
                <div className="stack-8" style={{ maxHeight: 360, overflowY: "auto" }}>
                  {runStatus.events.map((ev) => (
                    <div key={ev.id} className="small" style={{ paddingBottom: 8, borderBottom: "1px solid var(--border)" }}>
                      <span className="mono muted" style={{ marginRight: 8 }}>{ev.time_sec.toFixed(1)}s</span>
                      <strong>{ev.actor}:</strong> <span className="ink-2">{ev.message}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {!loading && screen === "report" && report && (
          <ReportView
            report={report}
            onRefresh={() => refreshReport(report.run_id)}
            onOpenEvidence={(ev) => setActiveEvidence(ev)}
            onBackToProgress={() => setScreen("progress")}
            onStartNew={resetAll}
          />
        )}
      </main>

      <ArchitectureDrawer open={archOpen} limits={limits} onClose={() => setArchOpen(false)} />
      <EvidenceDrawer record={activeEvidence} runId={report?.run_id || runStatus?.id || ""} onClose={() => setActiveEvidence(null)} />
    </>
  );
}
