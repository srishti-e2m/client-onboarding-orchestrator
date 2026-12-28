"""
Reasoning, Verification & Genuine Business Data Coverage Engine.
- NEVER invents revenue, traffic, rankings, reach, ads, or conversion figures.
- Computes metrics strictly from authorized/client-provided data.
- Lists the exact authorized data source required for every unavailable metric.
- Detects contradictions, disagreements, missing scope, and quarantined claims.
- Sets decision_needed=True to route through the Human Review gate before final locking.
"""

from app.services.llm import generate_json_with_llm


def build_data_coverage_matrix(
    audit_mode: str,
    authorized_sources: dict,
    tasks_by_spec: dict[str, dict],
    sample_metric: dict | None = None,
) -> tuple[list[dict], dict | None]:
    """
    Build the 10-row genuine business data matrix + optional calculated/verified metric object.
    """
    auth = authorized_sources or {}
    web_ok = tasks_by_spec.get("website", {}).get("status") == "succeeded"
    seo_ok = tasks_by_spec.get("seo", {}).get("status") == "succeeded"
    comp_ok = tasks_by_spec.get("competitors", {}).get("status") == "succeeded"
    soc_ok = tasks_by_spec.get("social", {}).get("status") == "succeeded"

    sessions = auth.get("ga4_sessions")
    conversions = auth.get("ga4_conversions")
    conv_label = (auth.get("conversion_label") or "conversions").strip()
    gsc_clicks = auth.get("gsc_clicks")
    gsc_impr = auth.get("gsc_impressions")
    revenue = auth.get("revenue_amount")
    rev_curr = auth.get("revenue_currency") or "INR"
    rev_period = auth.get("revenue_period") or "supplied period"
    social_reach = auth.get("social_reach")
    ad_spend = auth.get("ad_spend")
    psi_score = auth.get("pagespeed_mobile_score")

    # Calculate real metrics strictly when numerator & denominator exist
    conv_rate = round((conversions / sessions) * 100, 2) if (sessions and sessions > 0 and conversions is not None) else None
    gsc_ctr = round((gsc_clicks / gsc_impr) * 100, 2) if (gsc_impr and gsc_impr > 0 and gsc_clicks is not None) else None
    roas = round(revenue / ad_spend, 2) if (revenue is not None and ad_spend and ad_spend > 0) else None

    rows = [
        {
            "metric": "Website structure",
            "status": "measured" if (web_ok and audit_mode == "live") else ("simulated_demo" if web_ok else "unavailable"),
            "value": "Inspected live HTML" if (web_ok and audit_mode == "live") else ("Reference snapshot (demo)" if web_ok else "Unavailable"),
            "source_needed": "Approved website HTTPS URL",
        },
        {
            "metric": "Technical SEO",
            "status": "measured" if (seo_ok and audit_mode == "live") else ("simulated_demo" if seo_ok else "unavailable"),
            "value": "Parsed live head/headings/canonical" if (seo_ok and audit_mode == "live") else ("Reference FAQ/link note (demo)" if seo_ok else "Unavailable"),
            "source_needed": "Website HTML & SEO parser",
        },
        {
            "metric": "Page performance (mobile)",
            "status": "client_provided" if psi_score is not None else "unavailable",
            "value": f"{psi_score}/100 (mobile)" if psi_score is not None else "Unavailable",
            "source_needed": "Google PageSpeed Insights API or supplied score",
        },
        {
            "metric": "Website traffic (sessions)",
            "status": "client_provided" if sessions is not None else ("simulated_demo" if (audit_mode == "demo" and sample_metric) else "unavailable"),
            "value": f"{sessions:,} sessions" if sessions is not None else ("1,000 sessions (synthetic demo)" if (audit_mode == "demo" and sample_metric) else "Unavailable"),
            "source_needed": "Authorized Google Analytics 4 (GA4) property",
        },
        {
            "metric": "Search performance (GSC)",
            "status": "client_provided" if (gsc_clicks is not None and gsc_impr is not None) else "unavailable",
            "value": f"{gsc_clicks:,} clicks / {gsc_impr:,} impr ({gsc_ctr}% CTR)" if gsc_ctr is not None else "Unavailable",
            "source_needed": "Authorized Google Search Console access",
        },
        {
            "metric": "Revenue",
            "status": "client_provided" if revenue is not None else "unavailable",
            "value": f"{rev_curr} {revenue:,.2f} ({rev_period})" if revenue is not None else "Unavailable — never guessed",
            "source_needed": "Client-provided CRM, billing, or commerce export",
        },
        {
            "metric": "Social reach",
            "status": "client_provided" if social_reach is not None else "unavailable",
            "value": f"{social_reach:,} reached" if social_reach is not None else ("Unavailable (copy checked only)" if soc_ok else "Unavailable"),
            "source_needed": "Authorized social platform analytics (Meta/LinkedIn)",
        },
        {
            "metric": "Advertising performance",
            "status": "client_provided" if ad_spend is not None else "unavailable",
            "value": (f"{rev_curr} {ad_spend:,.2f} spend" + (f" · {roas}x ROAS" if roas is not None else "")) if ad_spend is not None else "Out of scope / unavailable",
            "source_needed": "Authorized Google Ads or Meta Ads access",
        },
        {
            "metric": "Competitor positioning",
            "status": "measured" if (comp_ok and audit_mode == "live") else ("simulated_demo" if comp_ok else "unavailable"),
            "value": "Public benchmark HTML compared" if (comp_ok and audit_mode == "live") else ("Reference locator compared (demo)" if comp_ok else "Unavailable — competitor URL needed"),
            "source_needed": "Approved public competitor URL(s). Competitor revenue is never guessed.",
        },
        {
            "metric": "Conversion rate",
            "status": "client_provided" if conv_rate is not None else ("simulated_demo" if (audit_mode == "demo" and sample_metric) else "unavailable"),
            "value": f"{conv_rate}% ({conversions:,}/{sessions:,} {conv_label})" if conv_rate is not None else (sample_metric["headline_pct"] + " (synthetic demo)" if (audit_mode == "demo" and sample_metric) else "Unavailable"),
            "source_needed": "Authorized GA4 conversions or client-provided funnel counts",
        },
    ]

    # Build primary chart metric object STRICTLY from authorized data (or demo sample in demo mode only!)
    metric_obj = None
    if sessions is not None and conversions is not None and sessions > 0:
        metric_obj = {
            "id": "M1",
            "title": f"What share of sessions led to {conv_label}?",
            "subtitle": f"Client-provided authorized data · {auth.get('data_source_note') or 'Supplied in intake'}",
            "headline_pct": f"{conv_rate}%",
            "headline_formula": f"{conversions:,} / {sessions:,}",
            "headline_caption": f"sessions reached {conv_label}",
            "denominator_note": "Calculated strictly from client-provided counts. Physical visits or revenue remain unknown unless supplied.",
            "secondary_note": (
                f"Revenue supplied: {rev_curr} {revenue:,.2f} ({rev_period})." if revenue is not None else None
            ),
            "steps": [
                {"label": "Sessions", "count": sessions, "pct": 100},
                {"label": conv_label.title()[:28], "count": conversions, "pct": round((conversions / sessions) * 100)},
            ],
        }
    elif audit_mode == "demo" and sample_metric:
        metric_obj = sample_metric

    return rows, metric_obj


async def verify_and_reason(
    client_name: str,
    objective: str,
    audit_mode: str,
    merged: dict,
    tasks_list: list[dict],
    peer_request: dict | None,
    data_coverage: list[dict],
) -> dict:
    """
    Reasoning & verification stage after deterministic code merge:
    - Detects specialist disagreements / contradictions
    - Flags missing material scope & quarantined claims
    - Calls optional LLM verifier (verifier_v1.txt) for richer reasoning
    - Sets decision_needed=True to route through Human Review before final locking
    """
    conflicts: list[str] = []
    caveats: list[str] = []
    decision_prompts: list[dict] = []

    for a in merged.get("actions", []):
        if a.get("has_disagreement"):
            msg = f"Disagreement on '{a['title']}': {a.get('disagreement_note')}"
            conflicts.append(msg)
            decision_prompts.append(
                {
                    "id": f"DEC-CONFLICT-{a['issue_code']}",
                    "title": f"Resolve specialist disagreement: {a['title']}",
                    "reason": a.get("disagreement_note") or "Specialists disagreed on priority or owner.",
                    "options": ["approve", "exclude"],
                    "status": "pending",
                }
            )

    for q in merged.get("quarantined_claims", []):
        caveats.append(f"Quarantined claim from {q['agent']}: {q['reason']}")

    failed_tasks = [t for t in tasks_list if t.get("status") in {"failed", "timed_out"}]
    for ft in failed_tasks:
        caveats.append(f"{ft['specialist'].title()} unavailable ({ft.get('error_code') or 'failed'}): excluded as unknown.")

    if peer_request and peer_request.get("status") == "timed_out":
        caveats.append("Peer cross-check timed out; report relies on direct evidence only.")

    unavailable_metrics = [r["metric"] for r in data_coverage if r["status"] == "unavailable"]
    if audit_mode == "live" and failed_tasks and merged.get("completion_count", 0) > 0:
        decision_prompts.append(
            {
                "id": "DEC-PARTIAL-LIVE",
                "title": f"Confirm releasing partial live audit ({merged['completion_count']}/{merged['total_count']})",
                "reason": (
                    f"Unavailable specialist(s): {', '.join(t['specialist'].title() for t in failed_tasks)}. "
                    "Confirm whether to publish now with explicit limitations."
                ),
                "options": ["accept_limitation", "approve"],
                "status": "pending",
            }
        )

    summary = (
        f"Verified {merged['completion_count']} of {merged['total_count']} specialist(s) for {client_name}. "
        f"{merged['action_count']} validated action(s) linked to evidence; "
        f"{len(unavailable_metrics)} business metric(s) honestly marked unavailable."
    )
    engine = "deterministic"

    # Optional LLM reasoning step when configured (never overrides code quarantine or invents numbers!)
    llm_out, used_llm = await generate_json_with_llm(
        "verifier_v1.txt",
        {
            "client_name": client_name,
            "objective": objective,
            "audit_mode": audit_mode,
            "coverage": f"{merged['completion_count']}/{merged['total_count']}",
            "findings": [
                {"priority": a["priority"], "title": a["title"], "fact": a["observed_fact"], "evidence": a["evidence_codes"]}
                for a in merged.get("actions", [])
            ],
            "conflicts": conflicts,
            "failed_tasks": [t["specialist"] for t in failed_tasks],
            "unavailable_metrics": unavailable_metrics,
        },
    )
    if used_llm and llm_out:
        engine = "llm_verified"
        if llm_out.get("summary"):
            summary = str(llm_out["summary"])[:500]
        for c in llm_out.get("caveats", [])[:4]:
            if isinstance(c, str) and c not in caveats:
                caveats.append(c)
        for cf in llm_out.get("conflicts", [])[:4]:
            if isinstance(cf, str) and cf not in conflicts:
                conflicts.append(cf)

    # Trigger human review gate ONLY when a real decision is needed (not on clean failed runs with 0/4)
    decision_needed = bool(decision_prompts) and merged.get("coverage_status") != "failed"

    return {
        "engine": engine,
        "summary": summary,
        "conflicts": conflicts,
        "caveats": caveats,
        "unavailable_metrics": unavailable_metrics,
        "decision_needed": decision_needed,
        "decision_prompts": decision_prompts,
    }
