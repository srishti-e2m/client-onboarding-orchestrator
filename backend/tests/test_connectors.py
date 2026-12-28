"""Tests for MCP adapter allowlist, Social comparator, LLM fallback, and connector status API."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.llm import maybe_polish_summary
from app.services.mcp_adapter import call_website_audit_mcp, normalize_mcp_result
from app.services.specialists import compare_social_post, safe_fetch_html


def test_mcp_rejects_unconfigured_or_disallowed_tool():
    with pytest.raises(ValueError):
        asyncio.run(call_website_audit_mcp("delete_all_data", "https://example.com", ["example.com"]))


def test_mcp_normalization_matches_evidence_contract():
    ev = normalize_mcp_result("audit_page_structure", "https://example.com", {"summary": "Found 1 H1 and FAQ section."})
    assert ev["kind"] == "mcp_audit"
    assert ev["url_approved"] is True
    assert ev["is_peer_context"] is False
    assert "H1" in ev["observation_text"]


def test_social_comparator_detects_listing_vs_detail():
    res = compare_social_post(
        "Meeting friends in Prahlad Nagar? Find us here.",
        "https://stores.thirdwavecoffeeroasters.com/location/ahmedabad",
        "https://stores.thirdwavecoffeeroasters.com/location/ahmedabad",
    )
    assert res["links_to_primary_listing"] is True
    assert res["post_word_count"] == 8


def test_ssrf_guard_blocks_private_host():
    with pytest.raises(ValueError):
        asyncio.run(safe_fetch_html("https://127.0.0.1/secret", ["127.0.0.1"]))


def test_llm_falls_back_cleanly_without_api_key():
    text, used_llm = asyncio.run(maybe_polish_summary("Template summary", ["Fact 1"]))
    assert text == "Template summary"
    assert used_llm is False


def test_connectors_status_endpoint():
    with TestClient(app) as client:
        r = client.get("/api/connectors/status")
        assert r.status_code == 200
        ids = {c["id"] for c in r.json()["connectors"]}
        assert {"postgres", "redis", "http_tools", "social_tool", "mcp", "llm", "ga4_gsc_ads"}.issubset(ids)


def test_celery_app_safety_configuration():
    from app.services.celery_app import celery_app

    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert "fieldwork.execute_run" in celery_app.tasks
