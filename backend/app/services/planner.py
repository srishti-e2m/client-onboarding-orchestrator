"""
Dynamic orchestrator planner — reads EVERY relevant intake field (name, target URL, objective,
audience, market, comparison URL, social posts, authorized data, notes, and revision feedback).
Separates Demo mode (curated showcase) cleanly from Live mode (any public HTTPS business).
"""

from app.services.llm import generate_json_with_llm
from app.services.sample_data import SAMPLE_CLIENTS
from app.services.url_utils import extract_host


def is_custom_brief(payload: dict, sample_key: str | None) -> bool:
    if not sample_key or sample_key not in SAMPLE_CLIENTS:
        return True
    base = SAMPLE_CLIENTS[sample_key]["intake"]
    core_diff = any(
        str(payload.get(k, "")).strip() != str(base[k]).strip()
        for k in ("name", "target_url", "objective", "audience", "market", "social_post", "social_destination")
    )
    comp = str(payload.get("comparison_url") or "").strip()
    comp_diff = comp != "" and comp != base["comparison_url"]
    return core_diff or comp_diff


def _normalize_posts(payload: dict) -> list[str]:
    posts = [p.strip() for p in (payload.get("social_posts") or []) if p and p.strip()]
    single = (payload.get("social_post") or "").strip()
    if single and single not in posts:
        posts.insert(0, single)
    return posts


def _build_dynamic_specialists(payload: dict, revision_feedback: str | None) -> list[dict]:
    """Deterministic business-specific plan built strictly from the actual intake fields."""
    name = payload["name"].strip()
    market = payload["market"].strip()
    audience = payload["audience"].strip()
    objective = payload["objective"].strip()
    target_url = payload["target_url"].strip()
    comp_url = (payload.get("comparison_url") or "").strip()
    posts = _normalize_posts(payload)
    notes = (payload.get("notes") or "").strip()
    auth = payload.get("authorized_sources") or {}

    fb_suffix = f" (Adjusted for reviewer feedback: {revision_feedback.strip()[:120]})" if revision_feedback else ""
    notes_hint = f" Note focus: {notes[:100]}." if notes else ""
    metrics_hint = (
        " Cross-reference against supplied GA4 conversion metrics."
        if auth.get("ga4_sessions") is not None and auth.get("ga4_conversions") is not None
        else ""
    )

    return [
        {
            "id": "website",
            "name": "Website",
            "role": "Pages, navigation, forms & conversion journey",
            "tools": "HTTP reader (SSRF-safe), DOM/link/form inspector, optional Website MCP",
            "checks": (
                f"Inspect {target_url} (plus 1 key internal page) for navigation clarity, mobile viewport, "
                f"forms/CTAs, repeated labels, and friction blocking {audience} in {market}.{notes_hint}{fb_suffix}"
            ),
            "question": f"Can {audience} in {market} clearly complete '{objective}' on {name}'s website?",
            "expected_output": "Fresh website evidence records (W1+) and validated conversion observations.",
            "why": f"Directly removes friction between landing on {name} and taking the target action.{metrics_hint}",
        },
        {
            "id": "seo",
            "name": "SEO",
            "role": "Metadata, headings, canonicals, indexability & internal links",
            "tools": "HTML head parser, heading hierarchy inspector, link & schema analyzer",
            "checks": (
                f"Audit title, meta description, H1–H3 outline, canonical URL, robots indexability, "
                f"image alt coverage, and internal linking for {name} targeting {market}.{fb_suffix}"
            ),
            "question": f"Are {name}'s key pages properly structured and indexable for searches in {market}?",
            "expected_output": "Fresh SEO evidence records (SE1+) with zero unverified ranking claims.",
            "why": f"Ensures {audience} searching in {market} can discover {name} and read clear snippets.",
        },
        {
            "id": "social",
            "name": "Social",
            "role": "Post copy, messaging consistency & destination alignment",
            "tools": "Multi-post copy & CTA analyzer, destination URL comparator",
            "checks": (
                f"Analyse {len(posts)} supplied post(s) for clarity, CTA specificity, messaging consistency "
                f"for {audience}, and destination alignment ({payload.get('social_destination') or target_url}).{fb_suffix}"
                if posts
                else f"No social posts supplied — flag missing social creative and note unavailable reach analytics.{fb_suffix}"
            ),
            "question": f"Do {name}'s supplied social posts guide {audience} straight toward '{objective}'?",
            "expected_output": "Fresh social evidence records (SO1+) without inventing reach or engagement.",
            "why": "Aligning social copy with its landing page prevents wasted clicks and message mismatch.",
        },
        {
            "id": "competitors",
            "name": "Competitors",
            "role": "Equivalent offering & benchmark positioning",
            "tools": "Side-by-side approved HTTPS HTML comparator",
            "checks": (
                f"Compare {name}'s page structure, CTAs, metadata, forms, and trust/value signals "
                f"against approved benchmark {comp_url} for {market}.{fb_suffix}"
                if comp_url
                else f"No competitor URL supplied — flag scope gap and request reviewer benchmark confirmation.{fb_suffix}"
            ),
            "question": f"How does {name}'s landing experience compare against equivalent offerings in {market}?",
            "expected_output": "Fresh side-by-side evidence records (C1+) — never competitor revenue guesses.",
            "why": f"Highlights concrete positioning gaps visible to {audience} comparing alternatives.",
        },
    ]


def build_plan_spec(payload: dict, sample_key: str | None, revision_feedback: str | None = None) -> dict:
    """Synchronous deterministic plan builder (used by seed scripts & tests)."""
    audit_mode = payload.get("audit_mode", "live")
    custom = is_custom_brief(payload, sample_key)
    comp = (payload.get("comparison_url") or "").strip()
    social_dest = (payload.get("social_destination") or payload["target_url"]).strip()

    # Demo mode preserves the curated showcase briefs cleanly when unmodified
    if audit_mode == "demo" and sample_key in SAMPLE_CLIENTS and not custom and not revision_feedback:
        sample = SAMPLE_CLIENTS[sample_key]
        approved_urls = [{"label": "Primary target", "url": payload["target_url"].strip(), "approved": True}]
        if sample_key == "A":
            approved_urls.append(
                {"label": sample["urls"]["T2"]["label"], "url": sample["urls"]["T2"]["url"], "approved": True}
            )
        if comp:
            approved_urls.append({"label": "Comparison benchmark", "url": comp, "approved": True})
        approved_hosts = sorted({extract_host(u["url"]) for u in approved_urls if u.get("url")})
        return {
            "audit_mode": "demo",
            "client_mode": "sample",
            "sample_key": sample_key,
            "planner_engine": "deterministic",
            "objective_summary": sample["plain_objective"],
            "specialists": sample["specialists"],
            "approved_urls": approved_urls,
            "approved_hosts": approved_hosts,
            "benchmark_missing": not bool(comp),
            "estimated_cost_usd": 0.45,
        }

    # Live mode (or modified/custom brief or revision request): build a genuinely dynamic plan!
    approved_urls = [{"label": "Primary target", "url": payload["target_url"].strip(), "approved": True}]
    if comp:
        approved_urls.append({"label": "Competitor benchmark", "url": comp, "approved": True})
    if social_dest and social_dest != payload["target_url"].strip():
        approved_urls.append({"label": "Social destination", "url": social_dest, "approved": True})
    approved_hosts = sorted({extract_host(u["url"]) for u in approved_urls if u.get("url")})

    summary = (
        f"Audit {payload['name'].strip()} in {payload['market'].strip()} to help "
        f"{payload['audience'].strip()} achieve: {payload['objective'].strip()}"
    )
    if revision_feedback:
        summary += f" (Revised per feedback: {revision_feedback.strip()[:140]})"

    return {
        "audit_mode": "live" if audit_mode == "live" or custom else "demo",
        "client_mode": "live" if audit_mode == "live" or custom else "sample",
        "sample_key": sample_key if (audit_mode == "demo" and not custom) else None,
        "planner_engine": "deterministic",
        "objective_summary": summary,
        "specialists": _build_dynamic_specialists(payload, revision_feedback),
        "approved_urls": approved_urls,
        "approved_hosts": approved_hosts,
        "benchmark_missing": not bool(comp),
        "estimated_cost_usd": 0.45 if comp else 0.35,
    }


async def generate_dynamic_plan(payload: dict, sample_key: str | None, revision_feedback: str | None = None) -> dict:
    """Async planner: uses LLM JSON generation for live/revised plans when configured, with deterministic fallback."""
    base = build_plan_spec(payload, sample_key, revision_feedback=revision_feedback)
    if base["audit_mode"] == "demo" and not revision_feedback:
        return base

    llm_context = {
        "client_name": payload.get("name"),
        "target_url": payload.get("target_url"),
        "objective": payload.get("objective"),
        "audience": payload.get("audience"),
        "market": payload.get("market"),
        "comparison_url": payload.get("comparison_url") or "",
        "social_posts": _normalize_posts(payload),
        "social_destination": payload.get("social_destination") or "",
        "notes": payload.get("notes") or "",
        "authorized_sources": payload.get("authorized_sources") or {},
        "revision_feedback": revision_feedback or "",
    }
    parsed, used_llm = await generate_json_with_llm("planner_v1.txt", llm_context)
    if used_llm and parsed:
        specs = parsed.get("specialists")
        required_ids = {"website", "seo", "social", "competitors"}
        if (
            isinstance(specs, list)
            and len(specs) == 4
            and {s.get("id") for s in specs if isinstance(s, dict)} == required_ids
        ):
            base["specialists"] = specs
            base["objective_summary"] = str(parsed.get("objective_summary") or base["objective_summary"])[:600]
            base["planner_engine"] = "llm"
    return base
