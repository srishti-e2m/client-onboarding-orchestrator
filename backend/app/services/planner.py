"""Deterministic plan generation and custom-brief detection (zero LLM work before approval)."""

from app.services.sample_data import SAMPLE_CLIENTS
from app.services.url_utils import extract_host


def is_custom_brief(payload: dict, sample_key: str | None) -> bool:
    if not sample_key or sample_key not in SAMPLE_CLIENTS:
        return True
    base = SAMPLE_CLIENTS[sample_key]["intake"]
    core_diff = any(
        str(payload.get(k, "")).strip() != str(base[k]).strip()
        for k in ("name", "target_url", "objective", "social_post", "social_destination")
    )
    comp = str(payload.get("comparison_url") or "").strip()
    comp_diff = comp != "" and comp != base["comparison_url"]
    return core_diff or comp_diff


def build_plan_spec(payload: dict, sample_key: str | None) -> dict:
    """Builds a structured, client-specific plan. Starts zero specialist tasks."""
    custom = is_custom_brief(payload, sample_key)
    ref_key = sample_key if sample_key in SAMPLE_CLIENTS else "A"
    sample = SAMPLE_CLIENTS[ref_key]

    approved_urls = [{"label": "Primary target", "url": payload["target_url"].strip(), "approved": True}]
    if ref_key == "A" and not custom:
        approved_urls.append(
            {"label": sample["urls"]["T2"]["label"], "url": sample["urls"]["T2"]["url"], "approved": True}
        )
    comp = (payload.get("comparison_url") or "").strip()
    if comp:
        approved_urls.append({"label": "Comparison benchmark", "url": comp, "approved": True})

    approved_hosts = sorted({extract_host(u["url"]) for u in approved_urls if u.get("url")})

    return {
        "client_mode": "custom" if custom else "sample",
        "sample_key": ref_key if not custom else sample_key,
        "objective_summary": payload["objective"].strip() if custom else sample["plain_objective"],
        "specialists": sample["specialists"],
        "approved_urls": approved_urls,
        "approved_hosts": approved_hosts,
        "benchmark_missing": not bool(comp),
        "estimated_cost_usd": 0.45,
    }
