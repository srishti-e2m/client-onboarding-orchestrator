"""Tests verifying anti-loop guardrails, concurrency caps, nested timeouts, and SSRF checks."""

import pytest

from app.services.limits import GuardrailViolation, RunBudgetTracker
from app.services.url_utils import is_url_in_allowlist, is_valid_https_url, normalize_url


def test_retry_cap_blocks_infinite_loops():
    t = RunBudgetTracker(max_retries_per_task=1)
    assert t.allow_retry(current_attempts=1, error_is_temporary=True) is True
    assert t.allow_retry(current_attempts=2, error_is_temporary=True) is False
    assert t.allow_retry(current_attempts=1, error_is_temporary=False) is False


def test_peer_hop_and_question_caps_prevent_recursive_agent_loops():
    t = RunBudgetTracker(max_peer_questions=1, max_peer_hops=1)
    t.consume_peer_question(hop_number=1)
    with pytest.raises(GuardrailViolation) as exc:
        t.consume_peer_question(hop_number=1)
    assert exc.value.code == "MAX_PEER_QUESTIONS"

    t2 = RunBudgetTracker(max_peer_questions=5, max_peer_hops=1)
    with pytest.raises(GuardrailViolation) as exc2:
        t2.consume_peer_question(hop_number=2)
    assert exc2.value.code == "MAX_PEER_HOPS"


def test_orchestrator_loop_cap():
    t = RunBudgetTracker(max_orchestrator_loops=1)
    t.consume_orchestrator_loop()
    with pytest.raises(GuardrailViolation) as exc:
        t.consume_orchestrator_loop()
    assert exc.value.code == "MAX_ORCHESTRATOR_LOOPS"


def test_remaining_timeout_picks_smallest_budget():
    t = RunBudgetTracker()
    assert t.remaining_timeout(requested_sec=45, elapsed_sec=110, run_timeout_sec=120) == 10
    assert t.remaining_timeout(requested_sec=10, elapsed_sec=5, run_timeout_sec=120) == 10


def test_url_normalization_and_ssrf_allowlist():
    norm = normalize_url("https://Stores.ThirdWaveCoffeeRoasters.com/store-pages/cafe?utm_source=demo&loc=ahm#faq")
    assert norm == "https://stores.thirdwavecoffeeroasters.com/store-pages/cafe?loc=ahm"

    assert is_valid_https_url("https://example.com/page") is True
    assert is_valid_https_url("http://example.com/page") is False
    assert is_valid_https_url("https://127.0.0.1/admin") is False
    assert is_valid_https_url("https://169.254.169.254/latest/meta-data") is False

    allowed = ["stores.thirdwavecoffeeroasters.com"]
    assert is_url_in_allowlist("https://stores.thirdwavecoffeeroasters.com/location/ahmedabad", allowed) is True
    assert is_url_in_allowlist("https://evil.example.com/phish", allowed) is False
