"use client";

import React, { useCallback, useEffect, useState } from "react";
import { ArchitectureDrawer } from "@/components/ArchitectureDrawer";
import { EvidenceDrawer } from "@/components/EvidenceDrawer";
import { LoginScreen } from "@/components/LoginScreen";
import { ReportView } from "@/components/ReportView";
import { api, clearStoredToken, getStoredToken, type AuthUser } from "@/lib/api";
import type {
  EvidenceRecord,
  IntakePayload,
  LimitsSnapshot,
  PlanData,
  ReportData,
  RunStatusData,
  SampleBrief,
  Screen
} from "@/lib/types";

export default function HomePage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authChecked, setAuthChecked] = useState<boolean>(false);
  const [screen, setScreen] = useState<Screen>("intake");
  const [samples, setSamples] = useState<SampleBrief[]>([]);
  const [limits, setLimits] = useState<LimitsSnapshot | null>(null);
  const [selectedKey, setSelectedKey] = useState<"A" | "B">("A");
  const [intake, setIntake] = useState<IntakePayload | null>(null);
  const [plan, setPlan] = useState<PlanData | null>(null);
  const [runStatus, setRunStatus] = useState<RunStatusData | null>(null);
  const [report, setReport] = useState<ReportData | null>(null);

  const [scenario, setScenario] = useState<"timeout" | "success">("timeout");
  const [noPeerReply, setNoPeerReply] = useState<boolean>(false);
  const [speed, setSpeed] = useState<number>(1);
  const [budgetCap, setBudgetCap] = useState<number>(0.5);
  const [overageApproved, setOverageApproved] = useState<boolean>(false);

  const [loading, setLoading] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [archOpen, setArchOpen] = useState<boolean>(false);
  const [activeEvidence, setActiveEvidence] = useState<EvidenceRecord | null>(null);

  useEffect(() => {
    let alive = true;
    const token = getStoredToken();
    const boot = token
      ? api.me().then((u) => { if (alive) setUser(u); }).catch(() => { clearStoredToken(); })
      : Promise.resolve();
    boot.finally(() => {
      if (alive) setAuthChecked(true);
    });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!user) return;
    let alive = true;
    setLoading(true);
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const savedRunId = params?.get("run");
    Promise.all([api.getSamples(), api.getLimits()])
      .then(async ([s, lim]) => {
        if (!alive) return;
        setSamples(s);
        setLimits(lim);
        const def = s.find((x) => x.key === "A") || s[0];
        if (def) {
          setSelectedKey(def.key);
          setIntake({ ...def.intake, budget_cap_usd: 0.5 });
        }
        // Reload durable run/report from PostgreSQL when refreshing with ?run=<id>
        if (savedRunId) {
          try {
            const st = await api.getRunStatus(savedRunId);
            if (!alive) return;
            setRunStatus(st);
            if (st.report_locked) {
              const rep = await api.getReport(savedRunId);
              if (!alive) return;
              setReport(rep);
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
    return () => {
      alive = false;
    };
  }, [user]);

  const refreshReport = useCallback(async (runId: string) => {
    const r = await api.getReport(runId);
    setReport(r);
  }, []);

  // Poll backend every 2 seconds while run is active
  useEffect(() => {
    if (!runStatus || runStatus.report_locked) return;
    const id = setInterval(async () => {
      try {
        const s = await api.getRunStatus(runStatus.id);
        setRunStatus(s);
        if (s.report_locked) {
          await refreshReport(s.id);
          setScreen("report");
        }
      } catch {
        /* retry next poll tick */
      }
    }, 2000);
    return () => clearInterval(id);
  }, [runStatus, refreshReport]);

  function selectSample(s: SampleBrief) {
    setSelectedKey(s.key);
    setIntake({ ...s.intake, budget_cap_usd: 0.5 });
    setPlan(null);
    setRunStatus(null);
    setReport(null);
    setError(null);
  }

  async function handleGeneratePlan(e: React.FormEvent) {
    e.preventDefault();
    if (!intake) return;
    setBusy(true);
    setError(null);
    try {
      const p = await api.submitIntake({ ...intake, budget_cap_usd: budgetCap });
      setPlan(p);
      setOverageApproved(false);
      setScreen("plan");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate plan.");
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
        scenario,
        no_peer_reply: noPeerReply,
        speed,
        budget_cap_usd: budgetCap,
        overage_approved: overageApproved,
        reviewer: "Demo reviewer",
        idempotency_key: `appr-${plan.id}-v${plan.version}`
      });
      const s = await api.getRunStatus(res.run_id);
      setRunStatus(s);
      if (typeof window !== "undefined") {
        window.history.replaceState({}, "", `${window.location.pathname}?run=${encodeURIComponent(res.run_id)}`);
      }
      setScreen("progress");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval blocked.");
    } finally {
      setBusy(false);
    }
  }

  function resetAll() {
    const def = samples.find((x) => x.key === selectedKey) || samples[0];
    setPlan(null);
    setRunStatus(null);
    setReport(null);
    setError(null);
    setOverageApproved(false);
    if (typeof window !== "undefined") window.history.replaceState({}, "", window.location.pathname);
    if (def) setIntake({ ...def.intake, budget_cap_usd: 0.5 });
    setScreen("intake");
  }

  const overBudget = plan ? budgetCap < plan.estimated_cost_usd : false;
  const canApprove = Boolean(
    plan && !plan.approved && plan.client_mode === "sample" && !plan.benchmark_missing && (!overBudget || overageApproved)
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
            <span className="pill">{user.full_name}</span>
            <button type="button" className="btn btn-sm" onClick={() => setArchOpen(true)}>Architecture &amp; limits</button>
            <button type="button" className="btn btn-sm" onClick={resetAll}>Reset</button>
            <button type="button" className="btn btn-sm" onClick={() => { clearStoredToken(); setUser(null); resetAll(); }}>Sign out</button>
          </div>
        </div>
      </header>

      <main className="container">
        {error && (
          <div className="banner banner-red" role="alert" style={{ marginBottom: 18 }}>
            <strong>Heads up:</strong> {error}
          </div>
        )}

        {loading && (
          <div className="card card-pad stack-8">
            <div className="strong">Loading onboarding studio…</div>
            <div className="small muted">Fetching seeded client briefs and enforced safety limits from FastAPI.</div>
          </div>
        )}

        {!loading && screen === "intake" && intake && (
          <div className="stack-16">
            <div className="hero-line">
              <div className="eyebrow">Good afternoon · New client onboarding</div>
              <h1 className="display-title">Prep a clear, proof-backed audit in minutes.</h1>
              <p className="page-sub">
                Pick one of our two sample clients or tweak the brief to preview a plan. Generating a plan starts zero agent work until you approve.
              </p>
            </div>

            {limits && (
              <div className="limits-strip">
                <span>Anti-loop caps:</span>
                <span>Retries <b>{limits.anti_loop.max_retries_per_task}</b></span>
                <span>Peer hops <b>{limits.anti_loop.max_peer_hops}</b></span>
                <span>Peer questions <b>{limits.anti_loop.max_peer_questions_per_run}</b></span>
                <span>Parallel workers <b>{limits.concurrency.max_concurrent_workers}</b></span>
                <span>Run limit <b>{limits.timeouts_sec.run_total}s</b></span>
              </div>
            )}

            <div className="sample-grid">
              {samples.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  className={`sample-card ${selectedKey === s.key ? "active" : ""}`}
                  onClick={() => selectSample(s)}
                >
                  <div className="mono-badge" style={{ background: s.key === "B" ? "var(--terra)" : "var(--teal)" }}>
                    {s.key === "B" ? "BT" : "TW"}
                  </div>
                  <div>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                      <strong style={{ fontSize: 15 }}>{s.name}</strong>
                      <span className={`pill ${selectedKey === s.key ? "pill-teal" : ""}`}>{s.short_label}</span>
                    </div>
                    <div className="small ink-2" style={{ marginTop: 4 }}>{s.intake.objective}</div>
                  </div>
                </button>
              ))}
            </div>

            <form className="card card-pad stack-16" onSubmit={handleGeneratePlan}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="f_name">Client name</label>
                  <input id="f_name" value={intake.name} onChange={(e) => setIntake({ ...intake, name: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_market">Market</label>
                  <input id="f_market" value={intake.market} onChange={(e) => setIntake({ ...intake, market: e.target.value })} required />
                </div>
                <div className="field full">
                  <label htmlFor="f_url">Primary target URL (public HTTPS)</label>
                  <input id="f_url" type="url" value={intake.target_url} onChange={(e) => setIntake({ ...intake, target_url: e.target.value })} required />
                </div>
                <div className="field full">
                  <label htmlFor="f_obj">Objective</label>
                  <textarea id="f_obj" rows={2} value={intake.objective} onChange={(e) => setIntake({ ...intake, objective: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_aud">Audience</label>
                  <input id="f_aud" value={intake.audience} onChange={(e) => setIntake({ ...intake, audience: e.target.value })} required />
                </div>
                <div className="field">
                  <label htmlFor="f_comp">Benchmark URL (leave blank to test prompt)</label>
                  <input id="f_comp" type="url" value={intake.comparison_url} onChange={(e) => setIntake({ ...intake, comparison_url: e.target.value })} />
                </div>
                <div className="field full">
                  <label htmlFor="f_post">Sample social post</label>
                  <input id="f_post" value={intake.social_post} onChange={(e) => setIntake({ ...intake, social_post: e.target.value })} required />
                </div>
              </div>
              <label style={{ display: "flex", gap: 9, alignItems: "flex-start", fontSize: 13, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={intake.scope_confirmed}
                  onChange={(e) => setIntake({ ...intake, scope_confirmed: e.target.checked })}
                  style={{ marginTop: 3, accentColor: "var(--teal)" }}
                />
                <span>I confirm these public demo sources are in scope. (Ads and private credentials remain outside scope.)</span>
              </label>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? "Building plan…" : "Generate plan →"}
                </button>
              </div>
            </form>
          </div>
        )}

        {!loading && screen === "plan" && plan && (
          <div className="stack-16">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div className="eyebrow">Plan v{plan.version} · Awaiting human approval</div>
                <h1 className="display-title">{plan.client_name}</h1>
                <p className="page-sub">{plan.objective_summary}</p>
              </div>
              <button type="button" className="btn btn-sm" onClick={() => setScreen("intake")}>Edit intake</button>
            </div>

            {plan.client_mode === "custom" && (
              <div className="banner banner-amber">
                <strong>Preview only:</strong> Sample findings are never attached to an unrelated custom brief. Restore a sample client to execute a demo run.
              </div>
            )}

            {plan.benchmark_missing && plan.client_mode === "sample" && (
              <div className="banner banner-amber" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <span><strong>Benchmark missing:</strong> Choose the matching sample benchmark before approving.</span>
                <button type="button" className="btn btn-sm btn-terra" onClick={async () => setPlan(await api.resolveBenchmark(plan.id))}>
                  Use matching sample benchmark
                </button>
              </div>
            )}

            <div className="grid-2">
              <div className="card">
                <div className="card-head">
                  <h2 className="card-title">Four parallel specialists</h2>
                  <span className="pill">Ads outside scope</span>
                </div>
                {plan.specialists.map((s) => (
                  <div key={s.id} style={{ padding: "14px 20px", borderBottom: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                      <strong>{s.name} · <span className="muted" style={{ fontWeight: 500 }}>{s.role}</span></strong>
                      <span className="tiny mono muted">{s.tools}</span>
                    </div>
                    <div className="small ink-2" style={{ marginTop: 4 }}>{s.checks}</div>
                    <div className="small" style={{ marginTop: 6, padding: "6px 10px", background: "var(--inset)", borderLeft: "2px solid var(--teal)", borderRadius: "0 6px 6px 0" }}>
                      <strong>Key question:</strong> {s.question}
                    </div>
                  </div>
                ))}
              </div>

              <div className="card card-pad stack-12">
                <h2 className="card-title">Run controls &amp; guardrails</h2>
                <label className="small" style={{ display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer" }}>
                  <input type="radio" name="scen" checked={scenario === "timeout"} onChange={() => setScenario("timeout")} />
                  <span><strong>Force Social timeout twice (default)</strong> — proves retry cap (1 retry) and partial report.</span>
                </label>
                <label className="small" style={{ display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer" }}>
                  <input type="radio" name="scen" checked={scenario === "success"} onChange={() => setScenario("success")} />
                  <span><strong>All succeed</strong> — full 4/4 coverage, 4 observations → 3 actions.</span>
                </label>
                <label className="small" style={{ display: "flex", gap: 8, alignItems: "center", cursor: "pointer" }}>
                  <input type="checkbox" checked={noPeerReply} onChange={(e) => setNoPeerReply(e.target.checked)} />
                  <span>Simulate no peer reply (omits E2 context)</span>
                </label>
                <div className="small" style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span>Speed:</span>
                  {[1, 2].map((sp) => (
                    <button key={sp} type="button" className={`btn btn-sm ${speed === sp ? "btn-primary" : ""}`} onClick={() => setSpeed(sp)}>
                      {sp}× {sp === 1 ? "Real" : "Fast"}
                    </button>
                  ))}
                </div>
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
            </div>
          </div>
        )}

        {!loading && screen === "progress" && runStatus && (
          <div className="stack-16">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div className="eyebrow">Live execution · {runStatus.id} · polling every 2s</div>
                <h1 className="display-title">{runStatus.client_name}</h1>
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span className="pill pill-teal">{runStatus.status}</span>
                {runStatus.report_locked && (
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => setScreen("report")}>Open report →</button>
                )}
              </div>
            </div>

            <div className="limits-strip">
              <span>Peer questions used: <b>{runStatus.guardrails.peer_questions_used}/{runStatus.limits.anti_loop.max_peer_questions_per_run}</b></span>
              <span>Hops used: <b>{runStatus.guardrails.peer_hops_used}/{runStatus.limits.anti_loop.max_peer_hops}</b></span>
              <span>Worker cap: <b>{runStatus.guardrails.max_workers_cap}</b></span>
              <span>Late writes rejected: <b>{runStatus.guardrails.late_writes_rejected}</b></span>
            </div>

            <div className="grid-2">
              <div className="card card-pad stack-12">
                <h2 className="card-title">Parallel specialist lanes</h2>
                {runStatus.tasks.map((t) => (
                  <div key={t.specialist} className="stack-8">
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5 }}>
                      <strong style={{ textTransform: "capitalize" }}>{t.specialist}</strong>
                      <span className="mono muted">{t.status} · Attempt {t.attempts}/{t.max_attempts || 1}</span>
                    </div>
                    <div className="track">
                      {(t.segments || []).map((seg, i) => {
                        const axis = runStatus.scenario === "timeout" ? 14 : 9;
                        const left = (seg.from / axis) * 100;
                        const width = Math.max(8, ((seg.to - seg.from || 2) / axis) * 100);
                        const cls = seg.type === "done" ? "bar-ok" : seg.type === "timeout" ? "bar-fail" : "bar-run";
                        return <div key={i} className={`bar ${cls}`} style={{ left: `${left}%`, width: `${Math.min(100 - left, width)}%` }}>{seg.label}</div>;
                      })}
                    </div>
                  </div>
                ))}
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
          />
        )}
      </main>

      <ArchitectureDrawer open={archOpen} limits={limits} onClose={() => setArchOpen(false)} />
      <EvidenceDrawer record={activeEvidence} runId={report?.run_id || runStatus?.id || ""} onClose={() => setActiveEvidence(null)} />
    </>
  );
}
