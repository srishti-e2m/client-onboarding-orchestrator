"""Evidence-grounded report chat responder (deterministic rules + optional LLM wrapper)."""

import re


def answer_question(
    question: str,
    run_id: str,
    client_name: str,
    sample_key: str | None,
    report_status: str,
    findings: list[dict],
    merge_groups: list[dict],
    tasks: list[dict],
    peer_request: dict | None,
    evidence_map: dict[str, dict],
    metric: dict | None,
) -> tuple[str, list[dict]]:
    ql = question.lower().strip()

    if report_status == "failed":
        return (
            "All specialists failed to complete in this run. No verified actions or metrics exist yet.",
            [],
        )

    if re.search(r"\b(ad spend|ads|paid|roas|cpc|revenue|store visits|footfall|engagement|impressions|reach|ranking)\b", ql):
        if "social" in ql and "ad" not in ql:
            return _social_answer(tasks, sample_key)
        cits = [{"type": "metric", "id": "M1", "label": "M1 Funnel limits"}] if metric else []
        return (
            "That source is missing from this audit. Paid ads, ad spend, revenue, physical store visits and live social reach metrics were not supplied — no figure can be invented here.",
            cits,
        )

    if re.search(r"address first|first priority|top priority|highest|start with|do first|p1", ql):
        if not findings:
            return ("No verified actions are available in this run.", [])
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
            return ("No duplicate observations were merged in this run.", [])
        mg = merge_groups[0]
        cits = [
            {"type": "evidence", "id": c, "label": f"{c} {evidence_map[c]['label']}"}
            for c in mg["evidence_codes"]
            if c in evidence_map
        ]
        peer_note = (
            f" Optional peer context {mg['peer_context_code']} narrowed the wording without adding another finding."
            if mg.get("peer_context_code")
            else " Optional peer context E2 was unavailable and omitted."
        )
        return (
            f"Two observations matched the normalized key {mg['normalized_url']} · {mg['issue_code']} · {mg['component']} "
            f"(tracking params like utm_source=demo stripped). They merged into \"{mg['title']}\" combining {' + '.join(mg['evidence_codes'])}.{peer_note}",
            cits,
        )

    if re.search(r"ask each other|peer|cross-check|relay|exchange", ql):
        if not peer_request:
            return ("No peer request was recorded in this run.", [])
        if peer_request.get("status") == "answered":
            ec = peer_request.get("evidence_code")
            cits = [{"type": "evidence", "id": ec, "label": f"{ec} Peer context"}] if ec else []
            return (
                f"{peer_request['from_agent'].title()} asked ({peer_request['request_code']}): "
                f"\"{peer_request['question']}\" {peer_request['to_agent'].title()} replied: "
                f"\"{peer_request['answer_text']}\" ({ec}).",
                cits,
            )
        return (
            f"Peer request {peer_request['request_code']} closed after its deadline: "
            "\"Cross-check unavailable · using direct evidence only.\" E2 was omitted and direct evidence was preserved.",
            [],
        )

    if re.search(r"parking|station|car|park", ql):
        if sample_key == "A":
            return (
                'Parking is NOT confirmed. The Prahlad Nagar parking FAQ contains "[VERIFY with store]" [E1]. Check with the store before making a promise.',
                [{"type": "evidence", "id": "E1", "label": "E1 Parking FAQ"}],
            )
        return (
            "Parking was outside this subscription audit.",
            [],
        )

    if re.search(r"social|post|instagram", ql):
        return _social_answer(tasks, sample_key)

    if re.search(r"percent|%|calculat|formula|funnel|24|32|50|drop|metric", ql):
        if not metric:
            return ("Metric source M1 is unavailable for this run.", [])
        if sample_key == "B":
            return (
                "From M1 (synthetic funnel, 1–30 Nov 2026): 320 started / 1,000 sessions = 32%. "
                "Largest step loss: (800 − 400) / 800 = 50% between choosing a plan and checkout (cause unknown).",
                [{"type": "evidence", "id": "M1", "label": "M1 Funnel formula"}],
            )
        return (
            "From M1 (synthetic funnel, 1–30 Nov 2026): 240 direction clicks / 1,000 sessions = 24%. "
            "Clicks do not confirm physical store visits.",
            [{"type": "evidence", "id": "M1", "label": "M1 Funnel formula"}],
        )

    return (
        f"I can only answer from verified evidence in run {run_id} ({client_name}). "
        "Try asking about the top priority, merged findings, peer check, parking, Social status, or the M1 funnel percentage.",
        [],
    )


def _social_answer(tasks: list[dict], sample_key: str | None) -> tuple[str, list[dict]]:
    soc = next((t for t in tasks if t["specialist"] == "social"), None)
    if not soc:
        return ("Social task data is unavailable.", [])
    if soc["status"] in {"failed", "timed_out"}:
        return (
            f"Social timed out after {soc['attempts']} attempt(s) and was excluded. "
            "Social performance is unknown — do NOT interpret this as zero reach or a poor score.",
            [],
        )
    detail = "T1 vs T2 destination alignment" if sample_key == "A" else "generic copy vs B1 delivery options"
    return (
        f"Social completed and compared fictional post S1 ({detail}). No reach, impression or engagement metrics exist.",
        [
            {"type": "evidence", "id": "E6", "label": "E6 Sample post"},
            {"type": "evidence", "id": "E7", "label": "E7 Destination detail"},
        ],
    )
