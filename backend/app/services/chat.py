"""
Evidence-grounded report chat assistant.
Works dynamically for ANY client & ANY live/demo report (never hardcodes sample business names!).
Uses server-side LLM with report_chat_v1.txt when configured, with strict deterministic fallback.
"""

import re

from app.services.llm import generate_chat_reply


async def answer_question_async(
    question: str,
    run_id: str,
    client_name: str,
    audit_mode: str,
    report_status: str,
    findings: list[dict],
    merge_groups: list[dict],
    tasks: list[dict],
    peer_request: dict | None,
    evidence_map: dict[str, dict],
    metric: dict | None,
    data_coverage: list[dict] | None = None,
    verification: dict | None = None,
) -> tuple[str, list[dict]]:
    if report_status == "failed":
        return (
            f"All specialists failed to complete in run {run_id} for {client_name}. "
            "No verified findings, metrics, or recommendations exist for this audit.",
            [],
        )

    # Optional grounded LLM answer when configured
    ctx = {
        "client_name": client_name,
        "audit_mode": audit_mode,
        "status": report_status,
        "findings": findings[:8],
        "evidence": {k: {"label": v.get("label"), "text": v.get("observation_text", "")[:260]} for k, v in evidence_map.items()},
        "metric": metric,
        "data_coverage": data_coverage or [],
        "verification": verification or {},
        "failed_tasks": [t["specialist"] for t in tasks if t["status"] in {"failed", "timed_out"}],
    }
    llm_text, used_llm = await generate_chat_reply(ctx, question)
    if used_llm and llm_text:
        cited_codes = [c for c in evidence_map.keys() if c in llm_text]
        cits = [{"type": "evidence", "id": c, "label": f"{c} {evidence_map[c]['label']}"} for c in cited_codes[:5]]
        return (llm_text, cits)

    return answer_question(
        question=question,
        run_id=run_id,
        client_name=client_name,
        audit_mode=audit_mode,
        report_status=report_status,
        findings=findings,
        merge_groups=merge_groups,
        tasks=tasks,
        peer_request=peer_request,
        evidence_map=evidence_map,
        metric=metric,
        data_coverage=data_coverage or [],
        verification=verification or {},
    )


def answer_question(
    question: str,
    run_id: str,
    client_name: str,
    audit_mode: str = "demo",
    report_status: str = "completed",
    findings: list[dict] | None = None,
    merge_groups: list[dict] | None = None,
    tasks: list[dict] | None = None,
    peer_request: dict | None = None,
    evidence_map: dict[str, dict] | None = None,
    metric: dict | None = None,
    data_coverage: list[dict] | None = None,
    verification: dict | None = None,
    sample_key: str | None = None,
) -> tuple[str, list[dict]]:
    findings = findings or []
    merge_groups = merge_groups or []
    tasks = tasks or []
    evidence_map = evidence_map or {}
    data_coverage = data_coverage or []
    ql = question.lower().strip()

    if report_status == "failed":
        return ("All specialists failed to complete in this run. No verified actions or metrics exist yet.", [])

    # Revenue / ads / traffic / reach / rankings — strictly check data_coverage, never invent!
    if re.search(r"\b(ad spend|ads|paid|roas|cpc|revenue|store visits|footfall|engagement|impressions|reach|ranking|traffic|sessions|gsc|search console)\b", ql):
        if "social" in ql and "ad" not in ql:
            return _social_answer(tasks, evidence_map, data_coverage)
        cov_map = {r["metric"].lower(): r for r in data_coverage}
        for key, row in cov_map.items():
            if any(tok in ql for tok in key.split()):
                if row["status"] in {"client_provided", "measured"}:
                    return (
                        f"{row['metric']}: {row['value']} (source: {row['source_needed']}).",
                        [{"type": "evidence", "id": "M1", "label": "M1 Authorized metric"}] if "M1" in evidence_map else [],
                    )
                return (
                    f"{row['metric']} is unavailable for {client_name} — we never invent business figures. "
                    f"To report it, please supply: {row['source_needed']}.",
                    [],
                )
        return (
            f"That metric is missing from this audit for {client_name}. Paid ads, revenue, live traffic, "
            "and social reach are reported only when authorized data is supplied — never guessed.",
            [{"type": "metric", "id": "M1", "label": "M1 Metric limits"}] if metric and "M1" in evidence_map else [],
        )

    if re.search(r"address first|first priority|top priority|highest|start with|do first|p1", ql):
        if not findings:
            return (f"No verified actions are available in run {run_id} for {client_name}.", [])
        top = findings[0]
        cits = [
            {"type": "evidence", "id": c, "label": f"{c} {evidence_map[c]['label']}"}
            for c in top["evidence_codes"]
            if c in evidence_map
        ]
        if top.get("peer_context_code") and top["peer_context_code"] in evidence_map:
            pc = top["peer_context_code"]
            cits.append({"type": "evidence", "id": pc, "label": f"{pc} (context)"})
        return (
            f'Address "{top["title"]}" ({top["priority"]}, Owner: {top["owner"]}) first. '
            f'{top["priority_reason"]} Observed fact: {top["observed_fact"]}',
            cits,
        )

    if re.search(r"merge|merged|combined|duplicate|overlap|dedup", ql):
        if not merge_groups:
            return (f"No duplicate observations were merged in run {run_id} for {client_name}.", [])
        mg = merge_groups[0]
        cits = [
            {"type": "evidence", "id": c, "label": f"{c} {evidence_map[c]['label']}"}
            for c in mg["evidence_codes"]
            if c in evidence_map
        ]
        peer_note = (
            f" Optional peer context {mg['peer_context_code']} added context without creating another finding."
            if mg.get("peer_context_code")
            else " No optional peer context was attached."
        )
        return (
            f"Two observations matched normalized key {mg['normalized_url']} · {mg['issue_code']} · {mg['component']}. "
            f"They merged into \"{mg['title']}\" combining {' + '.join(mg['evidence_codes'])}.{peer_note}",
            cits,
        )

    if re.search(r"ask each other|peer|cross-check|relay|exchange", ql):
        if not peer_request:
            return (f"No peer cross-check was triggered during run {run_id}.", [])
        if peer_request.get("status") == "answered":
            ec = peer_request.get("evidence_code")
            cits = [{"type": "evidence", "id": ec, "label": f"{ec} Peer context"}] if (ec and ec in evidence_map) else []
            return (
                f"{peer_request['from_agent'].title()} asked ({peer_request['request_code']}): "
                f"\"{peer_request['question']}\" {peer_request['to_agent'].title()} replied: "
                f"\"{peer_request['answer_text']}\".",
                cits,
            )
        return (
            f"Peer request {peer_request['request_code']} closed without a reply: "
            "\"Cross-check unavailable · using direct evidence only.\"",
            [],
        )

    if re.search(r"parking|station|car|park", ql):
        if "E1" in evidence_map and "parking" in str(evidence_map["E1"].get("label", "")).lower():
            return (
                'Parking is NOT confirmed. The parking FAQ contains "[VERIFY with store]" [E1]. Check with the store before promising parking.',
                [{"type": "evidence", "id": "E1", "label": "E1 Parking FAQ"}],
            )
        return (f"Parking was not part of this audit for {client_name}.", [])

    if re.search(r"social|post|instagram|linkedin", ql):
        return _social_answer(tasks, evidence_map, data_coverage)

    if re.search(r"percent|%|calculat|formula|funnel|conversion|24|32|50|drop|metric", ql):
        if not metric:
            return (
                f"No conversion or funnel numbers were supplied for {client_name}. "
                "Provide authorized GA4 sessions and conversion counts in intake to calculate a verified rate.",
                [],
            )
        return (
            f"From {metric['id']} ({metric['subtitle']}): {metric['headline_formula']} = {metric['headline_pct']} "
            f"{metric['headline_caption']}. {metric['denominator_note']}",
            [{"type": "evidence", "id": "M1", "label": "M1 Formula"}] if "M1" in evidence_map else [],
        )

    if re.search(r"conflict|caveat|missing|unavailable|limit|verify|review", ql):
        caveats = (verification or {}).get("caveats") or []
        unavail = (verification or {}).get("unavailable_metrics") or []
        parts = []
        if caveats:
            parts.append("Caveats: " + " | ".join(caveats[:3]))
        if unavail:
            parts.append("Unavailable metrics (never guessed): " + ", ".join(unavail) + ".")
        return (" ".join(parts) or "All completed checks passed validation with no unresolved conflicts.", [])

    return (
        f"Based strictly on run {run_id} ({client_name}, {audit_mode} mode): {len(findings)} validated action(s) exist. "
        "Ask about top priority, merged findings, peer cross-checks, Social status, conversion math, caveats, or missing business data (like revenue or traffic).",
        [],
    )


def _social_answer(tasks: list[dict], evidence_map: dict[str, dict], data_coverage: list[dict]) -> tuple[str, list[dict]]:
    soc = next((t for t in tasks if t["specialist"] == "social"), None)
    if not soc:
        return ("Social task data is unavailable.", [])
    if soc["status"] in {"failed", "timed_out"}:
        return (
            f"Social failed after {soc['attempts']} attempt(s) and was excluded. "
            "Social performance is unknown — never interpret failure as zero reach or a poor score.",
            [],
        )
    reach_row = next((r for r in data_coverage if r["metric"] == "Social reach"), None)
    reach_note = (
        f" Reach: {reach_row['value']}." if (reach_row and reach_row["status"] == "client_provided")
        else " Reach/engagement metrics are unavailable without authorized social analytics."
    )
    cits = [
        {"type": "evidence", "id": c, "label": f"{c} {evidence_map[c]['label']}"}
        for c in ("SO1", "E6", "E7")
        if c in evidence_map
    ]
    return (f"Social completed copy/destination checks.{reach_note}", cits)
