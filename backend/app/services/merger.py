"""Deterministic code-first finding validation, deduplication, quarantine and P1-P3 ranking."""

from app.services.url_utils import normalize_url

PRIORITY_ORDER = {"P1": 1, "P2": 2, "P3": 3}


def merge_and_rank(
    run_id: str,
    client_id: str,
    tasks: list[dict],
    raw_observations: list[dict],
    evidence_catalog: dict[str, dict],
    peer_request: dict | None = None,
    merged_copy: dict | None = None,
    metric: dict | None = None,
    metric_available: bool = True,
) -> dict:
    """
    Pure function deriving the final report strictly from succeeded tasks and validated evidence.
    - Quarantines any observation referencing missing/cross-client/peer-only evidence IDs.
    - Groups by normalized URL + issue_code + component (strips utm_* tracking params & fragments).
    - Ranks P1 -> P2 -> P3, ties broken by contributing agent count desc, then stable input order.
    - Preserves disagreements for human review.
    """
    valid_tasks = [t for t in tasks if t.get("run_id") == run_id]
    succeeded_agents = {t["specialist"] for t in valid_tasks if t.get("status") == "succeeded"}
    failed_tasks = [t for t in valid_tasks if t.get("status") in {"failed", "timed_out"}]
    total_count = len(valid_tasks) or 4
    completion_count = len(succeeded_agents)

    accepted: list[dict] = []
    quarantined: list[dict] = []

    for idx, obs in enumerate(raw_observations):
        if obs.get("agent") not in succeeded_agents:
            continue
        codes = list(obs.get("evidence_codes") or [])
        valid_codes = [
            c
            for c in codes
            if c in evidence_catalog
            and evidence_catalog[c].get("client_id") == client_id
            and not evidence_catalog[c].get("is_peer_context")
        ]
        if not valid_codes or len(valid_codes) != len(codes):
            bad = [c for c in codes if c not in valid_codes]
            quarantined.append(
                {
                    "agent": obs.get("agent_label", obs.get("agent")),
                    "title": obs.get("suggested_title") or obs.get("observed_fact", ""),
                    "reason": (
                        "No valid client-scoped evidence code attached."
                        if not valid_codes
                        else f"Contains unsupported or cross-client evidence code(s): {', '.join(bad)}."
                    ),
                }
            )
            continue
        item = dict(obs)
        item["evidence_codes"] = valid_codes
        item["_order"] = idx
        accepted.append(item)

    peer_answered = bool(
        peer_request
        and peer_request.get("status") == "answered"
        and peer_request.get("evidence_code") in evidence_catalog
        and evidence_catalog[peer_request["evidence_code"]].get("client_id") == client_id
        and peer_request.get("to_agent") in succeeded_agents
    )
    peer_code = peer_request["evidence_code"] if peer_answered else None

    groups: dict[str, dict] = {}
    for obs in accepted:
        norm = normalize_url(obs["target_url"])
        gkey = f"{norm}||{obs['issue_code']}||{obs['component']}"
        if gkey not in groups:
            groups[gkey] = {
                "group_key": gkey,
                "normalized_url": norm,
                "issue_code": obs["issue_code"],
                "component": obs["component"],
                "raw_observations": [],
                "agents": [],
                "agent_ids": [],
                "evidence_codes": [],
                "priorities": set(),
                "owners": set(),
            }
        g = groups[gkey]
        g["raw_observations"].append(obs)
        if obs["agent_label"] not in g["agents"]:
            g["agents"].append(obs["agent_label"])
            g["agent_ids"].append(obs["agent"])
        for c in obs["evidence_codes"]:
            if c not in g["evidence_codes"]:
                g["evidence_codes"].append(c)
        g["priorities"].add(obs["priority"])
        g["owners"].add(obs["owner"])

    actions: list[dict] = []
    merge_groups: list[dict] = []

    for order_idx, g in enumerate(groups.values()):
        is_merged = len(g["raw_observations"]) > 1
        sorted_pri = sorted(g["priorities"], key=lambda p: PRIORITY_ORDER.get(p, 9))
        priority = sorted_pri[0]
        has_disagreement = len(g["priorities"]) > 1 or len(g["owners"]) > 1
        first = g["raw_observations"][0]

        attaches_peer = bool(
            peer_code
            and peer_request
            and normalize_url(peer_request.get("target_url", "")) == g["normalized_url"]
            and peer_request.get("from_agent") in g["agent_ids"]
            and peer_request.get("to_agent") in g["agent_ids"]
        )

        if is_merged and merged_copy:
            title = merged_copy["title"]
            fact = merged_copy["observed_fact_with_peer"] if attaches_peer else merged_copy["observed_fact"]
            relevance = merged_copy["business_relevance"]
            next_step = merged_copy["proposed_next_step"]
        else:
            title = first["suggested_title"]
            fact = first["observed_fact"]
            relevance = first["business_relevance"]
            next_step = first["proposed_next_step"]

        action = {
            "group_key": g["group_key"],
            "normalized_url": g["normalized_url"],
            "issue_code": g["issue_code"],
            "component": g["component"],
            "is_merged": is_merged,
            "priority": priority,
            "priority_reason": first["priority_reason"],
            "title": title,
            "observed_fact": fact,
            "business_relevance": relevance,
            "proposed_next_step": next_step,
            "owner": " / ".join(sorted(g["owners"])),
            "contributing_agents": g["agents"],
            "evidence_codes": g["evidence_codes"],
            "peer_context_code": peer_code if attaches_peer else None,
            "has_disagreement": has_disagreement,
            "disagreement_note": (
                f"Specialist disagreement preserved: priorities={sorted(g['priorities'])}, owners={sorted(g['owners'])}."
                if has_disagreement
                else None
            ),
            "raw_observations": g["raw_observations"],
            "_order": order_idx,
        }
        actions.append(action)
        if is_merged:
            merge_groups.append(
                {
                    "group_key": g["group_key"],
                    "title": title,
                    "normalized_url": g["normalized_url"],
                    "issue_code": g["issue_code"],
                    "component": g["component"],
                    "raw_observations": g["raw_observations"],
                    "evidence_codes": g["evidence_codes"],
                    "peer_context_code": action["peer_context_code"],
                }
            )

    actions.sort(key=lambda a: (PRIORITY_ORDER.get(a["priority"], 9), -len(a["contributing_agents"]), a["_order"]))
    for i, a in enumerate(actions):
        a["rank_order"] = i
        a.pop("_order", None)

    if completion_count == total_count:
        status = "completed"
    elif completion_count > 0:
        status = "partial"
    else:
        status = "failed"

    limitations: list[dict] = []
    for ft in failed_tasks:
        limitations.append(
            {
                "type": "failed_task",
                "title": f"{ft['specialist'].title()} unavailable ({ft.get('attempts', 0)} attempt(s))",
                "detail": (
                    f"{ft['specialist'].title()} timed out on all permitted attempts and was excluded. "
                    "Channel status is unknown — never interpret as zero reach or a poor score."
                ),
            }
        )
    if peer_request and peer_request.get("status") == "timed_out":
        limitations.append(
            {
                "type": "peer_unavailable",
                "title": "Cross-check unavailable · using direct evidence only",
                "detail": (
                    f"Peer request {peer_request.get('request_code')} closed after its deadline. "
                    "Direct findings were kept and optional peer context (E2) was omitted."
                ),
            }
        )
    limitations.append(
        {
            "type": "scope",
            "title": "Ads outside scope",
            "detail": "No paid ad creative, spend, or private ad-account data was supplied.",
        }
    )
    for q in quarantined:
        limitations.append(
            {
                "type": "quarantined",
                "title": f"Quarantined unsupported claim ({q['agent']})",
                "detail": f"{q['title']} — {q['reason']}",
            }
        )

    final_metric = metric if (metric_available and metric) else None
    missing_metric_reason = None if final_metric else "Metric source (M1) is unavailable for this run."

    return {
        "coverage_status": status,
        "completion_count": completion_count,
        "total_count": total_count,
        "raw_observation_count": len(accepted),
        "action_count": len(actions),
        "actions": actions,
        "merge_groups": merge_groups,
        "peer_context_code": peer_code,
        "limitations": limitations,
        "quarantined_claims": quarantined,
        "metric": final_metric,
        "missing_metric_reason": missing_metric_reason,
    }
