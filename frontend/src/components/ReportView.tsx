"use client";

import React, { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { EvidenceRecord, ReportData } from "@/lib/types";

interface Props {
  report: ReportData;
  onRefresh: () => Promise<void>;
  onOpenEvidence: (ev: EvidenceRecord) => void;
  onBackToProgress: () => void;
  onStartNew: () => void;
}

const SUGGESTIONS_LIVE = [
  "What should we address first and why?",
  "What business data is missing?",
  "What caveats or conflicts were flagged?",
  "How did Social perform?",
  "What was our revenue?",
  "What was our ad spend?"
];

const SUGGESTIONS_DEMO = [
  "What should we address first and why?",
  "Why were these merged?",
  "What did the agents ask each other?",
  "Is parking confirmed?",
  "How did Social perform?",
  "How was the percentage calculated?",
  "What was our ad spend?"
];

export function ReportView({ report, onRefresh, onOpenEvidence, onBackToProgress, onStartNew }: Props) {
  const [agentTab, setAgentTab] = useState<string>("all");
  const [teamFilter, setTeamFilter] = useState<string>("all");
  const [mergeOpen, setMergeOpen] = useState<boolean>(false);
  const [chatInput, setChatInput] = useState<string>("");
  const [chatBusy, setChatBusy] = useState<boolean>(false);
  const [noteInput, setNoteInput] = useState<string>("");
  const [noteBusy, setNoteBusy] = useState<boolean>(false);
  const [reviewBusyId, setReviewBusyId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [report.messages.length]);

  const isFailed = report.coverage_status === "failed" || report.completion_count === 0;
  const initials = report.client.name.split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  const top = report.findings[0];
  const suggestions = report.audit_mode === "live" ? SUGGESTIONS_LIVE : SUGGESTIONS_DEMO;

  function flash(msg: string) {
    setToast(msg);
    setTimeout(() => setToast(null), 2600);
  }

  async function handleReview(findingId: string, status: "reviewed" | "flagged" | "resolved") {
    if (reviewBusyId) return;
    setReviewBusyId(findingId);
    try {
      await api.reviewFinding(report.run_id, findingId, status);
      await onRefresh();
      flash(`Updated status → ${status}`);
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not update review status");
    } finally {
      setReviewBusyId(null);
    }
  }

  async function handleNoteSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!noteInput.trim() || noteBusy) return;
    setNoteBusy(true);
    try {
      await api.addNote(report.run_id, "General report note", noteInput.trim(), "report");
      setNoteInput("");
      await onRefresh();
      flash("Note saved to PostgreSQL");
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not save note");
    } finally {
      setNoteBusy(false);
    }
  }

  async function sendQuestion(q: string) {
    if (!q.trim() || chatBusy) return;
    setChatBusy(true);
    setChatInput("");
    try {
      await api.askChat(report.run_id, q.trim());
      await onRefresh();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Chat failed");
    } finally {
      setChatBusy(false);
    }
  }

  function exportMarkdown() {
    const blob = new Blob([report.summary_markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${report.client.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-audit.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    flash("Downloaded Markdown summary");
  }

  // Explicit FAILED AUDIT screen — NEVER shows "Complete Report"!
  if (isFailed) {
    return (
      <div className="stack-16">
        <div className="banner banner-red stack-12">
          <div className="eyebrow" style={{ color: "var(--red)" }}>
            Failed Audit · {report.audit_mode.toUpperCase()} MODE · {report.run_id}
          </div>
          <h1 className="display-title" style={{ fontSize: 28, color: "#6B1A19" }}>
            Audit unsuccessful — 0 of {report.total_count} specialists completed
          </h1>
          <p className="small" style={{ margin: 0 }}>
            No verified evidence could be collected for <strong>{report.client.name}</strong>. We never substitute sample findings,
            fake scores, or invented metrics when an audit fails.
          </p>
        </div>

        <div className="card card-pad stack-12">
          <h2 className="card-title">Specialist failure breakdown</h2>
          <table className="table">
            <thead>
              <tr><th>Specialist</th><th>Attempts</th><th>Duration</th><th>Error</th></tr>
            </thead>
            <tbody>
              {report.tasks.map((t) => (
                <tr key={t.specialist}>
                  <td className="strong" style={{ textTransform: "capitalize" }}>{t.specialist}</td>
                  <td className="mono">{t.attempts}</td>
                  <td className="mono">{(t.measured_duration_sec ?? t.elapsed_sec).toFixed(2)}s</td>
                  <td className="small ink-2">
                    <span className="mono strong">{t.error_code || "FAILED"}</span>
                    {t.error_message ? ` — ${t.error_message}` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="btn btn-primary" onClick={onStartNew}>Start new audit</button>
            <button type="button" className="btn" onClick={onBackToProgress}>Inspect run timeline</button>
          </div>
        </div>
      </div>
    );
  }

  const owners = Array.from(new Set(report.findings.map((f) => f.owner)));
  const visibleFindings = report.findings.filter((f) => {
    if (teamFilter === "all") return true;
    if (teamFilter === "flagged") return f.review_status === "flagged";
    return f.owner === teamFilter;
  });

  const covBadge = (st: string) =>
    st === "measured" || st === "client_provided"
      ? "pill pill-green"
      : st === "simulated_demo"
        ? "pill pill-amber"
        : "pill";

  return (
    <div className="stack-16">
      {toast && (
        <div style={{ position: "fixed", bottom: 20, left: "50%", transform: "translateX(-50%)", background: "var(--ink)", color: "#fff", padding: "8px 16px", borderRadius: 999, fontSize: 12.5, zIndex: 100 }}>
          {toast}
        </div>
      )}

      {/* Cover band */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, flexWrap: "wrap" }}>
        <div style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
          <div className="mono-badge" style={{ background: report.audit_mode === "live" ? "var(--teal)" : "var(--terra)", width: 46, height: 46, fontSize: 17 }}>
            {initials}
          </div>
          <div>
            <div className="eyebrow" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <span>{report.coverage_status === "partial" ? "Partial Report" : "Complete Report"} · Plan v{report.plan_version} · {report.run_id}</span>
              <span className={`pill ${report.audit_mode === "live" ? "pill-green" : "pill-amber"}`}>
                {report.audit_mode === "live" ? "Live Audit" : "Demo Simulation"}
              </span>
            </div>
            <h1 className="display-title">{report.client.name}</h1>
            <p className="page-sub">{report.client.objective}</p>
          </div>
        </div>
        <div className="no-print" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn btn-sm" onClick={onBackToProgress}>Replay timeline</button>
          <button type="button" className="btn btn-sm" onClick={exportMarkdown}>Export .md</button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => window.print()}>Print / Save PDF</button>
        </div>
      </div>

      {/* Coverage Banner */}
      <div className={`banner ${report.coverage_status === "partial" ? "banner-amber" : "banner-green"}`}>
        <strong>
          {report.coverage_status === "partial"
            ? `Partial report · ${report.completion_count} of ${report.total_count} specialists completed.`
            : `Complete coverage · ${report.completion_count} of ${report.total_count} specialists completed.`}
        </strong>{" "}
        {report.coverage_status === "partial"
          ? "Failed channel(s) are marked unavailable/unknown — never zero reach or a poor score."
          : "All four specialists returned validated evidence for this run."}
      </div>

      {/* 3-pillar Executive Summary */}
      <div className="grid-3">
        <div className="card card-pad stack-8">
          <div className="tiny muted strong">1 · WHAT WE FOUND</div>
          <div className="serif strong" style={{ fontSize: 19 }}>
            {report.action_count} validated action{report.action_count === 1 ? "" : "s"}
          </div>
          <div className="small ink-2">From {report.raw_observation_count} observation(s) linked to fresh evidence.</div>
        </div>
        <div className="card card-pad stack-8" style={{ borderLeft: "3px solid var(--teal)" }}>
          <div className="tiny muted strong">2 · DO THIS FIRST</div>
          <div className="serif strong" style={{ fontSize: 17 }}>
            {top ? `${top.priority}: ${top.title}` : "No priority actions flagged"}
          </div>
          {top && <div className="small ink-2">Owner: {top.owner} · Proof: {top.evidence_codes.join(" + ")}</div>}
        </div>
        <div className="card card-pad stack-8" style={{ background: report.coverage_status === "partial" ? "var(--amber-soft)" : "var(--surface)" }}>
          <div className="tiny muted strong">3 · NOT CHECKED / UNAVAILABLE</div>
          <div className="serif strong" style={{ fontSize: 17 }}>
            {report.verification?.unavailable_metrics?.length
              ? `${report.verification.unavailable_metrics.length} business metric(s) unavailable`
              : "See scope limits"}
          </div>
          <div className="small ink-2">Never invented — requires authorized client sources listed below.</div>
        </div>
      </div>

      <div className="grid-2">
        <div className="stack-16">
          {/* Chapter 01 · Business Data & Verified Metric */}
          <section>
            <div className="chapter-head">
              <h2 className="chapter-title"><span className="chapter-kicker">01</span>Business data &amp; coverage</h2>
              <span className="tiny muted">Zero invented revenue, reach, traffic, or ranking figures</span>
            </div>

            {report.metric ? (
              <div className="card card-pad stack-12" style={{ marginBottom: 14 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
                  <div>
                    <div className="tiny mono muted">{report.metric.id} · {report.metric.subtitle}</div>
                    <h3 className="card-title">{report.metric.title}</h3>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div className="serif" style={{ fontSize: 30, fontWeight: 700, color: "var(--teal)", lineHeight: 1 }}>
                      {report.metric.headline_pct}
                    </div>
                    <div className="tiny mono muted">{report.metric.headline_formula}</div>
                  </div>
                </div>
                <div className="stack-8">
                  {report.metric.steps.map((s, i) => (
                    <div key={s.label} style={{ display: "grid", gridTemplateColumns: "150px 1fr 90px", gap: 10, alignItems: "center" }}>
                      <span className="small strong">{s.label}</span>
                      <div style={{ height: 18, background: "var(--inset)", borderRadius: 4, overflow: "hidden" }}>
                        <div style={{ height: "100%", width: `${s.pct}%`, background: i === report.metric!.steps.length - 1 ? "var(--teal)" : "#78AAAA", borderRadius: 4 }} />
                      </div>
                      <span className="mono tiny" style={{ textAlign: "right" }}>{s.count.toLocaleString()} ({s.pct}%)</span>
                    </div>
                  ))}
                </div>
                {report.metric.secondary_note && (
                  <div className="inset small" style={{ borderLeft: "3px solid var(--teal)" }}>{report.metric.secondary_note}</div>
                )}
                <div className="small muted" style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                  <span>{report.metric.denominator_note}</span>
                  {report.evidence.M1 && (
                    <button type="button" className="ev-chip" onClick={() => onOpenEvidence(report.evidence.M1)}>
                      M1 Inspect formula
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="inset small ink-2" style={{ marginBottom: 14 }}>
                <strong>No funnel or revenue numbers supplied:</strong> {report.missing_metric_reason || "Supply authorized GA4 sessions/conversions in intake to calculate real rates."}
              </div>
            )}

            {report.data_coverage && report.data_coverage.length > 0 && (
              <div className="card" style={{ overflowX: "auto" }}>
                <table className="table" style={{ border: 0 }}>
                  <thead>
                    <tr><th>Business Metric</th><th>Status</th><th>Value</th><th>Authorized Source Needed</th></tr>
                  </thead>
                  <tbody>
                    {report.data_coverage.map((row) => (
                      <tr key={row.metric}>
                        <td className="strong">{row.metric}</td>
                        <td><span className={covBadge(row.status)}>{row.status.replace(/_/g, " ")}</span></td>
                        <td className="small">{row.value}</td>
                        <td className="tiny muted">{row.source_needed}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Chapter 02 · Specialist Sections */}
          <section>
            <div className="chapter-head">
              <h2 className="chapter-title"><span className="chapter-kicker">02</span>Specialist sections</h2>
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap" }} className="no-print">
                {["all", "website", "seo", "social", "competitors"].map((id) => (
                  <button
                    key={id}
                    type="button"
                    className={`btn btn-sm ${agentTab === id ? "btn-primary" : ""}`}
                    onClick={() => setAgentTab(id)}
                  >
                    {id === "all" ? "All" : id[0].toUpperCase() + id.slice(1)}
                  </button>
                ))}
              </div>
            </div>
            <div className="stack-12">
              {report.tasks
                .filter((t) => agentTab === "all" || agentTab === t.specialist)
                .map((t) => {
                  const ok = t.status === "succeeded";
                  const obsList = Array.isArray(t.raw_observation)
                    ? t.raw_observation
                    : t.raw_observation
                      ? [t.raw_observation]
                      : [];
                  const dur = t.measured_duration_sec ?? t.elapsed_sec;
                  return (
                    <div key={t.specialist} className="card card-pad stack-8" style={{ borderLeft: `3px solid ${ok ? "var(--green)" : "var(--red)"}` }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                        <strong style={{ fontSize: 15, textTransform: "capitalize" }}>{t.specialist} agent</strong>
                        <span className={`pill ${ok ? "pill-green" : "pill-red"}`}>
                          {ok ? `Verified · ${dur.toFixed(2)}s (${t.attempts} attempt${t.attempts === 1 ? "" : "s"})` : `Unavailable (${t.attempts} attempt${t.attempts === 1 ? "" : "s"})`}
                        </span>
                      </div>
                      {ok && obsList.length > 0 ? (
                        obsList.map((o, idx) => {
                          const obs = o as { observed_fact?: string; evidence_codes?: string[] };
                          return (
                            <div key={idx} className="stack-8">
                              <div className="small ink-2">{obs.observed_fact}</div>
                              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                                {(obs.evidence_codes || []).map((c) =>
                                  report.evidence[c] ? (
                                    <button key={c} type="button" className="ev-chip" onClick={() => onOpenEvidence(report.evidence[c])}>
                                      {c} · {report.evidence[c].label}
                                    </button>
                                  ) : null
                                )}
                              </div>
                            </div>
                          );
                        })
                      ) : (
                        <div className="small ink-2">
                          <span className="mono strong">{t.error_code || "UNAVAILABLE"}:</span>{" "}
                          {t.error_message || "No verified data collected from this specialist."}
                        </div>
                      )}
                    </div>
                  );
                })}
            </div>
          </section>

          {/* Chapter 03 · Merge proof */}
          <section>
            <div className="chapter-head">
              <h2 className="chapter-title"><span className="chapter-kicker">03</span>Deduplication &amp; verification</h2>
              <button type="button" className="btn btn-sm no-print" onClick={() => setMergeOpen(!mergeOpen)}>
                {mergeOpen ? "Hide merge details" : "Why merged?"}
              </button>
            </div>
            <div className="stack-12">
              <div className="inset small">
                <strong>{report.raw_observation_count} observation(s) became {report.action_count} prioritised action(s)</strong>{" "}
                ({report.merge_groups.length} merged group{report.merge_groups.length === 1 ? "" : "s"}).
                {mergeOpen && report.merge_groups.map((mg) => (
                  <div key={mg.group_key} className="stack-8" style={{ marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
                    <div className="mono">{mg.normalized_url} | {mg.issue_code} | {mg.component}</div>
                    <div>
                      Combined <strong>{mg.evidence_codes.join(" + ")}</strong> into <em>{mg.title}</em>
                      {mg.peer_context_code ? ` (plus peer context ${mg.peer_context_code})` : ""}.
                    </div>
                  </div>
                ))}
              </div>
              {report.verification && (
                <div className="card card-pad stack-8">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong className="small">Reasoning &amp; verification summary</strong>
                    <span className="pill pill-teal">{report.verification.engine}</span>
                  </div>
                  <div className="small ink-2">{report.verification.summary}</div>
                  {report.verification.human_reviewed_by && (
                    <div className="tiny" style={{ color: "var(--green)" }}>
                      Human review completed by {report.verification.human_reviewed_by}
                      {report.verification.human_note ? ` — "${report.verification.human_note}"` : ""}
                    </div>
                  )}
                  {report.verification.conflicts.length > 0 && (
                    <div className="banner banner-amber small">
                      <strong>Conflicts detected:</strong> {report.verification.conflicts.join(" · ")}
                    </div>
                  )}
                </div>
              )}
            </div>
          </section>

          {/* Chapter 04 · Prioritised Suggestions */}
          <section>
            <div className="chapter-head">
              <h2 className="chapter-title"><span className="chapter-kicker">04</span>Prioritised suggestions</h2>
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap" }} className="no-print">
                <button type="button" className={`btn btn-sm ${teamFilter === "all" ? "btn-primary" : ""}`} onClick={() => setTeamFilter("all")}>All ({report.findings.length})</button>
                {owners.map((ow) => (
                  <button key={ow} type="button" className={`btn btn-sm ${teamFilter === ow ? "btn-primary" : ""}`} onClick={() => setTeamFilter(ow)}>{ow}</button>
                ))}
                <button type="button" className={`btn btn-sm ${teamFilter === "flagged" ? "btn-primary" : ""}`} onClick={() => setTeamFilter("flagged")}>Flagged</button>
              </div>
            </div>
            <div className="stack-12">
              {visibleFindings.length === 0 ? (
                <div className="inset small muted">No actions match this filter.</div>
              ) : (
                visibleFindings.map((f) => (
                  <article key={f.id} className="card card-pad stack-12" style={{ borderLeft: `3px solid ${f.priority === "P1" ? "var(--red)" : f.priority === "P2" ? "var(--teal)" : "var(--border-strong)"}` }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10, flexWrap: "wrap" }}>
                      <div>
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 4 }}>
                          <span className={`pill ${f.priority === "P1" ? "pill-red" : f.priority === "P2" ? "pill-teal" : ""}`}>{f.priority}</span>
                          {f.is_merged && <span className="pill pill-terra">Merged</span>}
                          <span className="tiny muted">Owner: {f.owner}</span>
                        </div>
                        <h3 className="serif" style={{ margin: 0, fontSize: 18 }}>{f.title}</h3>
                      </div>
                      <span className={`pill ${f.review_status === "flagged" ? "pill-amber" : f.review_status === "reviewed" ? "pill-green" : ""}`}>
                        {f.review_status}
                      </span>
                    </div>
                    <div className="grid-3 small ink-2">
                      <div><div className="tiny muted strong">WHAT WE SPOTTED</div>{f.observed_fact}</div>
                      <div><div className="tiny muted strong">WHY IT MATTERS</div>{f.business_relevance}</div>
                      <div><div className="tiny muted strong">SUGGESTED NEXT STEP</div>{f.proposed_next_step}</div>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        {f.evidence_codes.map((c) =>
                          report.evidence[c] ? (
                            <button key={c} type="button" className="ev-chip" onClick={() => onOpenEvidence(report.evidence[c])}>
                              {c} · {report.evidence[c].label}
                            </button>
                          ) : null
                        )}
                      </div>
                      <div className="no-print" style={{ display: "flex", gap: 6 }}>
                        <button type="button" className="btn btn-sm" disabled={reviewBusyId === f.id} onClick={() => handleReview(f.id, "reviewed")}>Mark reviewed</button>
                        <button type="button" className="btn btn-sm" disabled={reviewBusyId === f.id} onClick={() => handleReview(f.id, f.review_status === "flagged" ? "resolved" : "flagged")}>
                          {f.review_status === "flagged" ? "Resolve flag" : "Flag"}
                        </button>
                      </div>
                    </div>
                  </article>
                ))
              )}
            </div>
          </section>

          {/* Chapter 05 · Guardrails & Log */}
          <section>
            <div className="chapter-head">
              <h2 className="chapter-title"><span className="chapter-kicker">05</span>Guardrails &amp; reviewer log</h2>
            </div>
            <div className="card card-pad stack-12">
              <div className="limits-strip">
                <span>Mode: <b>{report.audit_mode}</b></span>
                <span>Idempotency: <b>{report.idempotency_key}</b></span>
                <span>Allowlist: <b>{report.client.approved_hosts.join(", ")}</b></span>
              </div>
              <div className="stack-8">
                {report.limitations.map((l, i) => (
                  <div key={i} className="inset small">
                    <strong>{l.title}:</strong> <span className="ink-2">{l.detail}</span>
                  </div>
                ))}
              </div>
              <form onSubmit={handleNoteSubmit} className="no-print" style={{ display: "flex", gap: 8 }}>
                <input
                  type="text"
                  value={noteInput}
                  onChange={(e) => setNoteInput(e.target.value)}
                  placeholder="Add a review note (saved in PostgreSQL)…"
                  style={{ flex: 1, padding: "8px 11px", borderRadius: 7, border: "1px solid var(--border-strong)" }}
                />
                <button type="submit" className="btn btn-sm btn-primary" disabled={noteBusy}>{noteBusy ? "Saving…" : "Save note"}</button>
              </form>
              <div className="stack-8">
                {report.reviews.map((r) => (
                  <div key={r.id} className="small" style={{ padding: "7px 10px", borderBottom: "1px solid var(--border)" }}>
                    <span className={`pill ${r.entry_type === "flag" && !r.resolved ? "pill-amber" : "pill-teal"}`} style={{ marginRight: 6 }}>
                      {r.entry_type === "flag" && !r.resolved ? "Open flag" : r.entry_type}
                    </span>
                    <strong>{r.item_label}:</strong> <span className="ink-2">{r.note_text}</span>
                    <span className="tiny muted"> — {r.author}</span>
                  </div>
                ))}
              </div>
            </div>
          </section>
        </div>

        {/* Sticky Follow-up Chat */}
        <aside className="chat-col" style={{ position: "sticky", top: 76 }}>
          <div className="card" style={{ display: "flex", flexDirection: "column", maxHeight: "calc(100vh - 100px)" }}>
            <div className="card-head">
              <div>
                <h2 className="card-title">Ask about this report</h2>
                <div className="tiny muted">Strictly scoped to {report.client.name} · {report.run_id}</div>
              </div>
            </div>
            <div style={{ padding: "10px 12px", background: "var(--inset)", borderBottom: "1px solid var(--border)", display: "flex", flexWrap: "wrap", gap: 5 }}>
              {suggestions.map((sq) => (
                <button
                  key={sq}
                  type="button"
                  onClick={() => sendQuestion(sq)}
                  style={{ padding: "4px 9px", borderRadius: 999, border: "1px solid var(--border-strong)", background: "#fff", fontSize: 11.5, cursor: "pointer", color: "var(--ink-2)" }}
                >
                  {sq}
                </button>
              ))}
            </div>
            <div style={{ padding: 14, overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 10, minHeight: 220 }}>
              {report.messages.map((m) => (
                <div
                  key={m.id}
                  style={{
                    padding: "9px 12px",
                    borderRadius: 8,
                    fontSize: 12.5,
                    alignSelf: m.role === "user" ? "flex-end" : "stretch",
                    background: m.role === "user" ? "var(--teal)" : "var(--inset)",
                    color: m.role === "user" ? "#fff" : "var(--ink)"
                  }}
                >
                  <div>{m.content}</div>
                  {m.citations.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
                      {m.citations.map((c) => (
                        <button
                          key={c.id}
                          type="button"
                          className="ev-chip"
                          onClick={() => report.evidence[c.id] && onOpenEvidence(report.evidence[c.id])}
                        >
                          {c.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
              <div ref={chatEndRef} />
            </div>
            <form
              onSubmit={(e) => { e.preventDefault(); sendQuestion(chatInput); }}
              style={{ padding: 10, borderTop: "1px solid var(--border)", display: "flex", gap: 8 }}
            >
              <input
                type="text"
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Ask about proof, revenue, gaps…"
                style={{ flex: 1, padding: "8px 10px", borderRadius: 7, border: "1px solid var(--border-strong)" }}
              />
              <button type="submit" className="btn btn-sm btn-primary" disabled={chatBusy}>
                {chatBusy ? "…" : "Ask"}
              </button>
            </form>
          </div>
        </aside>
      </div>
    </div>
  );
}
