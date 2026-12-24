"""Tests for deterministic deduplication, quarantine, peer exclusion, and ranking."""

from app.services.merger import merge_and_rank
from app.services.sample_data import SAMPLE_CLIENTS


def _catalog(client_key: str) -> dict:
    sample = SAMPLE_CLIENTS[client_key]
    return {
        code: {**ev, "client_id": f"CLI-{client_key}"}
        for code, ev in sample["evidence"].items()
    }


def test_client_a_partial_with_peer_reply_omits_social():
    sample = SAMPLE_CLIENTS["A"]
    tasks = [
        {"run_id": "R1", "specialist": "website", "status": "succeeded", "attempts": 1},
        {"run_id": "R1", "specialist": "seo", "status": "succeeded", "attempts": 1},
        {"run_id": "R1", "specialist": "competitors", "status": "succeeded", "attempts": 1},
        {"run_id": "R1", "specialist": "social", "status": "failed", "attempts": 2},
    ]
    pr = {
        "request_code": "REQ-001",
        "from_agent": "seo",
        "to_agent": "website",
        "target_url": sample["urls"]["T2"]["url"],
        "status": "answered",
        "evidence_code": "E2",
    }
    rep = merge_and_rank("R1", "CLI-A", tasks, sample["raw_observations"], _catalog("A"), pr, sample["merged_copy"], sample["metric"])
    assert rep["coverage_status"] == "partial"
    assert rep["completion_count"] == 3
    assert rep["raw_observation_count"] == 3
    assert rep["action_count"] == 2
    assert rep["actions"][0]["priority"] == "P1"
    assert rep["actions"][0]["is_merged"] is True
    assert rep["actions"][0]["peer_context_code"] == "E2"
    all_codes = {c for a in rep["actions"] for c in a["evidence_codes"]}
    assert "E6" not in all_codes and "E7" not in all_codes


def test_suppressed_peer_reply_omits_e2_and_keeps_merge():
    sample = SAMPLE_CLIENTS["A"]
    tasks = [
        {"run_id": "R2", "specialist": "website", "status": "succeeded", "attempts": 1},
        {"run_id": "R2", "specialist": "seo", "status": "succeeded", "attempts": 1},
        {"run_id": "R2", "specialist": "competitors", "status": "succeeded", "attempts": 1},
        {"run_id": "R2", "specialist": "social", "status": "failed", "attempts": 2},
    ]
    pr = {"request_code": "REQ-001", "from_agent": "seo", "to_agent": "website", "status": "timed_out", "evidence_code": None}
    rep = merge_and_rank("R2", "CLI-A", tasks, sample["raw_observations"], _catalog("A"), pr, sample["merged_copy"], sample["metric"])
    assert rep["peer_context_code"] is None
    assert rep["actions"][0]["evidence_codes"] == ["E1", "E3"]
    assert rep["actions"][0]["peer_context_code"] is None


def test_client_b_distinct_issues_on_same_url_survive():
    sample = SAMPLE_CLIENTS["B"]
    tasks = [
        {"run_id": "RB", "specialist": s, "status": "succeeded", "attempts": 1}
        for s in ("website", "seo", "social", "competitors")
    ]
    rep = merge_and_rank("RB", "CLI-B", tasks, sample["raw_observations"], _catalog("B"), None, sample["merged_copy"], sample["metric"])
    assert rep["coverage_status"] == "completed"
    assert rep["raw_observation_count"] == 4
    assert rep["action_count"] == 3
    assert len(rep["merge_groups"]) == 1


def test_zero_success_tasks_returns_failed_state():
    sample = SAMPLE_CLIENTS["A"]
    tasks = [
        {"run_id": "RZ", "specialist": s, "status": "failed", "attempts": 2}
        for s in ("website", "seo", "social", "competitors")
    ]
    rep = merge_and_rank("RZ", "CLI-A", tasks, sample["raw_observations"], _catalog("A"))
    assert rep["coverage_status"] == "failed"
    assert rep["action_count"] == 0


def test_invalid_evidence_code_is_quarantined():
    sample = SAMPLE_CLIENTS["A"]
    tasks = [{"run_id": "RQ", "specialist": "website", "status": "succeeded", "attempts": 1}]
    bad_obs = [
        {
            "agent": "website",
            "agent_label": "Website",
            "target_url": sample["urls"]["T2"]["url"],
            "issue_code": "FAKE",
            "component": "faq",
            "priority": "P1",
            "priority_reason": "test",
            "owner": "Content",
            "suggested_title": "Unsupported claim",
            "observed_fact": "Invented",
            "business_relevance": "None",
            "proposed_next_step": "None",
            "evidence_codes": ["E999"],
        }
    ]
    rep = merge_and_rank("RQ", "CLI-A", tasks, bad_obs, _catalog("A"))
    assert rep["action_count"] == 0
    assert len(rep["quarantined_claims"]) == 1
