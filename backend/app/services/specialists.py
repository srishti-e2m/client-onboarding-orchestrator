"""
Real read-only specialist tool runners (Website, SEO, Social, Competitors).
- Every specialist captures FRESH Evidence records + validated SpecialistObservation outputs.
- Every specialist has its own timeout, retry policy (temporary errors only!), and wall-clock timing.
- Validates EVERY request & redirect against client approved_hosts allowlist (SSRF guard).
- Treats webpage text strictly as untrusted data, never instructions.
- On failure, returns status='failed' with explicit error details — NEVER sample fallback data!
"""

import asyncio
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.models.schemas import SpecialistObservation
from app.services.mcp_adapter import call_website_audit_mcp, is_mcp_configured
from app.services.url_utils import is_url_in_allowlist


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%d %b %Y")


def _is_temporary_error(exc: Exception) -> bool:
    """Retry ONLY transient network/timeout/5xx errors — never 401/403/404/SSRF blocks."""
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 500, 502, 503, 504}
    return False


async def safe_fetch_html(url: str, allowed_hosts: list[str], timeout_sec: float | None = None) -> tuple[str, str]:
    """Read-only HTTPS GET with manual redirect validation against approved client hosts."""
    if not is_url_in_allowlist(url, allowed_hosts):
        raise ValueError(f"URL blocked by SSRF/scope allowlist: {url}")

    limit = min(timeout_sec or settings.tool_timeout_sec, settings.tool_timeout_sec)
    current = url
    max_redirects = 3
    headers = {"User-Agent": "FieldworkAuditBot/1.0 (+read-only-authorized-onboarding)"}
    async with httpx.AsyncClient(timeout=limit, follow_redirects=False, headers=headers) as client:
        for _ in range(max_redirects + 1):
            resp = await client.get(current)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    break
                next_url = urljoin(current, loc)
                if not is_url_in_allowlist(next_url, allowed_hosts):
                    raise ValueError(f"Redirect blocked by SSRF/scope allowlist: {next_url}")
                current = next_url
                continue
            resp.raise_for_status()
            return resp.text, current
    raise ValueError("Too many redirects while fetching approved page.")


def _find_repeated(items: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    for x in items:
        key = x.strip()
        if len(key) >= 3:
            counts[key] = counts.get(key, 0) + 1
    return [k for k, v in counts.items() if v > 1][:8]


def _extract_website_metrics(html: str, final_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    host = (urlparse(final_url).hostname or "").lower()
    anchors = soup.find_all("a")
    link_texts = [a.get_text(" ", strip=True) for a in anchors if a.get_text(" ", strip=True)]
    empty_links = sum(1 for a in anchors if not (a.get("href") or "").strip() or a.get("href", "").strip() == "#")
    nav = soup.find("nav")
    nav_links = [a.get_text(" ", strip=True) for a in nav.find_all("a") if a.get_text(" ", strip=True)][:12] if nav else []
    forms = soup.find_all("form")
    viewport = soup.find("meta", attrs={"name": "viewport"})
    cta_words = ("book", "contact", "buy", "subscribe", "start", "shop", "directions", "get started", "order", "sign up")
    cta_links = [t for t in link_texts if any(w in t.lower() for w in cta_words)][:8]
    internal_urls = []
    for a in anchors:
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(final_url, href)
        if (urlparse(full).hostname or "").lower() == host and full != final_url and full not in internal_urls:
            internal_urls.append(full)
    return {
        "final_url": final_url,
        "title": soup.title.get_text(strip=True) if soup.title else "",
        "h1": [h.get_text(" ", strip=True) for h in soup.find_all("h1")][:5],
        "has_viewport": bool(viewport),
        "nav_link_count": len(nav_links),
        "nav_links_sample": nav_links[:6],
        "form_count": len(forms),
        "cta_count": len(cta_links),
        "cta_sample": cta_links[:5],
        "has_directions_link": any("direction" in t.lower() for t in link_texts),
        "has_verify_placeholder": "[verify" in text.lower(),
        "empty_link_count": empty_links,
        "total_links": len(anchors),
        "repeated_link_texts": _find_repeated(link_texts),
        "internal_url_sample": internal_urls[:5],
        "word_count": len(text.split()),
    }


def _extract_seo_metrics(html: str, final_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    host = (urlparse(final_url).hostname or "").lower()
    title = soup.title.get_text(strip=True) if soup.title else ""
    meta_desc = soup.find("meta", attrs={"name": "description"})
    desc_text = (meta_desc.get("content") or "").strip() if meta_desc else ""
    canonical = soup.find("link", attrs={"rel": lambda v: v and "canonical" in [x.lower() for x in (v if isinstance(v, list) else [v])]})
    robots = soup.find("meta", attrs={"name": "robots"})
    robots_text = (robots.get("content") or "").strip().lower() if robots else ""
    h1s = [h.get_text(" ", strip=True) for h in soup.find_all("h1") if h.get_text(" ", strip=True)]
    headings = [f"{h.name.upper()}: {h.get_text(' ', strip=True)}" for h in soup.find_all(["h1", "h2", "h3"]) if h.get_text(" ", strip=True)][:15]
    imgs = soup.find_all("img")
    imgs_missing_alt = sum(1 for im in imgs if not (im.get("alt") or "").strip())
    anchors = soup.find_all("a")
    internal_cnt = 0
    external_cnt = 0
    for a in anchors:
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        parsed_h = (urlparse(urljoin(final_url, href)).hostname or "").lower()
        if parsed_h == host:
            internal_cnt += 1
        elif parsed_h:
            external_cnt += 1
    schemas = soup.find_all("script", attrs={"type": "application/ld+json"})
    return {
        "final_url": final_url,
        "title": title,
        "title_length": len(title),
        "meta_description_present": bool(desc_text),
        "meta_description_length": len(desc_text),
        "canonical_url": (canonical.get("href") or "").strip() if canonical else "",
        "noindex": "noindex" in robots_text,
        "robots_directive": robots_text or "index, follow (default)",
        "h1_count": len(h1s),
        "h1_sample": h1s[:3],
        "heading_outline": headings,
        "img_count": len(imgs),
        "imgs_missing_alt": imgs_missing_alt,
        "internal_links": internal_cnt,
        "external_links": external_cnt,
        "schema_blocks": len(schemas),
        "faq_verify_hits": soup.get_text(" ", strip=True).lower().count("[verify"),
    }


def compare_social_post(post_copy: str, destination_url: str, primary_url: str) -> dict:
    """Deterministic copy & destination alignment check (zero reach/engagement invention)."""
    p_low = post_copy.lower()
    cta_words = ("visit", "click", "book", "shop", "order", "discover", "directions", "find us", "subscribe", "try", "learn", "get")
    offer_words = ("delivery", "plan", "subscription", "directions", "map", "discount", "free", "book", "menu", "demo", "trial", "pricing")
    return {
        "post_word_count": len(post_copy.split()),
        "links_to_primary_listing": destination_url.rstrip("/") == primary_url.rstrip("/") if destination_url else True,
        "has_cta": any(k in p_low for k in cta_words),
        "mentions_offer_detail": any(k in p_low for k in offer_words),
    }


async def inspect_website_page(url: str, allowed_hosts: list[str]) -> dict:
    html, final_url = await safe_fetch_html(url, allowed_hosts)
    return _extract_website_metrics(html, final_url)


async def inspect_seo_page(url: str, allowed_hosts: list[str]) -> dict:
    html, final_url = await safe_fetch_html(url, allowed_hosts)
    return _extract_seo_metrics(html, final_url)


async def compare_benchmark(client_url: str, benchmark_url: str, allowed_hosts: list[str]) -> dict:
    c_info = await inspect_website_page(client_url, allowed_hosts)
    b_info = await inspect_website_page(benchmark_url, allowed_hosts)
    return {"client_page": c_info, "benchmark_page": b_info}


def _make_evidence(code: str, kind: str, kind_label: str, label: str, url: str | None, section: str, text: str, disclaimer: str, is_peer: bool = False) -> dict:
    return {
        "code": code,
        "kind": kind,
        "kind_label": kind_label,
        "label": label,
        "source_url": url,
        "url_approved": bool(url),
        "page_section": section,
        "captured_date": _today(),
        "observation_text": text,
        "arithmetic": None,
        "disclaimer": disclaimer,
        "is_peer_context": is_peer,
    }


async def run_live_specialist(
    specialist: str,
    client_ctx: dict,
    max_retries: int = 1,
    attempt_timeout_sec: float | None = None,
) -> dict:
    """
    Execute one specialist with its own tools, timeout, retry policy (temporary failures only),
    measured wall-clock time, fresh evidence, and Pydantic-validated observations.
    Never returns sample/fake data on failure.
    """
    target_url = client_ctx["target_url"]
    comp_url = client_ctx.get("comparison_url") or ""
    allowed_hosts = list(client_ctx.get("approved_hosts") or [])
    posts = list(client_ctx.get("social_posts") or [])
    social_dest = client_ctx.get("social_destination") or target_url
    objective = client_ctx.get("objective") or ""
    market = client_ctx.get("market") or ""
    audience = client_ctx.get("audience") or ""
    allow_crawl = bool((client_ctx.get("authorized_sources") or {}).get("allow_live_crawl", True))

    timeout_cap = min(attempt_timeout_sec or settings.attempt_timeout_sec, settings.attempt_timeout_sec)
    started = time.monotonic()
    tool_calls: list[dict] = []
    attempts = 0
    last_error_code = None
    last_error_msg = None

    while attempts <= max_retries:
        attempts += 1
        t0 = time.monotonic()
        try:
            async with asyncio.timeout(timeout_cap):
                evidence_list: list[dict] = []
                observations: list[dict] = []
                summary_meta: dict = {}

                if specialist == "social":
                    # Social works directly from supplied posts (never requires crawling private social networks)
                    if not posts:
                        return {
                            "status": "failed",
                            "attempts": attempts,
                            "measured_duration_sec": round(time.monotonic() - started, 3),
                            "error_code": "MISSING_SOCIAL_POSTS",
                            "error_message": "No sample social posts were supplied in intake. Social analytics API is unauthorized.",
                            "tool_calls": [{"tool": "compare_social_post", "status": "skipped_no_input", "duration_sec": 0.0}],
                            "evidence": [],
                            "observations": [],
                            "metadata": {},
                        }
                    analyses = [compare_social_post(p, social_dest, target_url) for p in posts]
                    tool_calls.append({"tool": "compare_social_post", "status": "ok", "duration_sec": round(time.monotonic() - t0, 3)})
                    specific_count = sum(1 for a in analyses if a["mentions_offer_detail"])
                    cta_count = sum(1 for a in analyses if a["has_cta"])
                    ev_code = "SO1"
                    evidence_list.append(
                        _make_evidence(
                            ev_code,
                            "supplied_post",
                            "Client-supplied social post(s)",
                            f"{len(posts)} supplied post(s)",
                            social_dest or None,
                            "Intake social copy & destination",
                            f"Analysed {len(posts)} supplied post(s): {cta_count}/{len(posts)} include a clear CTA word, {specific_count}/{len(posts)} mention offer/action details. Sample: \"{posts[0][:140]}\". Destination: {social_dest}.",
                            "Freshly analysed from intake copy. Live social reach/engagement require authorized Meta/Instagram/LinkedIn analytics.",
                        )
                    )
                    if specific_count < len(posts) or cta_count < len(posts):
                        obs = SpecialistObservation(
                            agent="social",
                            agent_label="Social",
                            target_url=social_dest or target_url,
                            issue_code="POST_CLARITY",
                            component="supplied_posts",
                            priority="P2" if cta_count == 0 else "P3",
                            priority_reason="Messaging clarity improvement based directly on supplied post copy.",
                            owner="Social",
                            suggested_title="Clarify offer & call-to-action in social posts",
                            observed_fact=f"Of {len(posts)} supplied post(s), {cta_count} include a CTA cue and {specific_count} mention a concrete offer or destination action.",
                            business_relevance=f"Specific copy helps {audience} in {market} understand what awaits on {social_dest} before clicking.",
                            proposed_next_step=f"Test naming the primary offer linked to '{objective[:80]}' and linking straight to the most relevant action page.",
                            evidence_codes=[ev_code],
                        )
                        observations.append(obs.model_dump())
                    elif analyses[0]["links_to_primary_listing"]:
                        obs = SpecialistObservation(
                            agent="social",
                            agent_label="Social",
                            target_url=social_dest or target_url,
                            issue_code="POST_TARGET",
                            component="supplied_posts",
                            priority="P3",
                            priority_reason="Optional routing test for social traffic.",
                            owner="Social",
                            suggested_title="Test deep-linking campaign posts to a dedicated conversion page",
                            observed_fact=f"Supplied post(s) point directly to the primary URL ({target_url}).",
                            business_relevance=f"For {audience}, deep-linking directly to the action page often reduces navigation friction.",
                            proposed_next_step="Test pairing offer-specific posts with a dedicated conversion URL and track clicks via authorized analytics.",
                            evidence_codes=[ev_code],
                        )
                        observations.append(obs.model_dump())
                    summary_meta = {"posts_analysed": len(posts), "cta_count": cta_count, "specific_count": specific_count}

                else:
                    if not allow_crawl:
                        raise PermissionError("Live crawl permission was not authorized in intake.")

                    if specialist == "website":
                        if is_mcp_configured():
                            mcp_ev = await call_website_audit_mcp("audit_page_structure", target_url, allowed_hosts)
                            mcp_ev["code"] = "W1"
                            evidence_list.append(mcp_ev)
                            tool_calls.append({"tool": "website_audit_mcp", "status": "ok", "duration_sec": round(time.monotonic() - t0, 3)})
                            obs = SpecialistObservation(
                                agent="website",
                                agent_label="Website",
                                target_url=target_url,
                                issue_code="MCP_AUDIT",
                                component="primary_page",
                                priority="P2",
                                priority_reason="Observation from authorized Website Audit MCP tool.",
                                owner="Web",
                                suggested_title="Review Website Audit MCP findings",
                                observed_fact=mcp_ev["observation_text"][:280],
                                business_relevance=f"Supports conversion clarity for {audience} in {market}.",
                                proposed_next_step="Validate flagged page elements and assign fixes to the Web team.",
                                evidence_codes=["W1"],
                            )
                            observations.append(obs.model_dump())
                            summary_meta = {"source": "mcp"}
                        else:
                            html, final_url = await safe_fetch_html(target_url, allowed_hosts)
                            info = _extract_website_metrics(html, final_url)
                            tool_calls.append({"tool": "safe_fetch_html", "status": "ok", "duration_sec": round(time.monotonic() - t0, 3)})
                            evidence_list.append(
                                _make_evidence(
                                    "W1",
                                    "live_fetch",
                                    "Live page inspection",
                                    "Homepage / primary page DOM",
                                    final_url,
                                    "Primary target page",
                                    f"Title: '{info['title'][:90]}'. Viewport meta: {info['has_viewport']}. Nav links: {info['nav_link_count']}. Forms: {info['form_count']}. CTAs detected: {info['cta_count']} ({', '.join(info['cta_sample'][:3]) or 'none'}). Empty/# links: {info['empty_link_count']}. Repeated link labels: {', '.join(info['repeated_link_texts'][:4]) or 'none'}. [VERIFY] placeholders: {info['has_verify_placeholder']}.",
                                    "Freshly fetched read-only HTML snapshot during this audit run. No live browser JS rendering.",
                                )
                            )
                            if info["has_verify_placeholder"]:
                                observations.append(
                                    SpecialistObservation(
                                        agent="website",
                                        agent_label="Website",
                                        target_url=final_url,
                                        issue_code="VISIT_INFO",
                                        component="page_copy",
                                        priority="P1",
                                        priority_reason="Unresolved placeholder copy directly hurts visitor trust and conversion.",
                                        owner="Content",
                                        suggested_title="Resolve unverified placeholder text on primary page",
                                        observed_fact="Detected '[VERIFY' placeholder marker inside the live rendered HTML text.",
                                        business_relevance=f"Unfinished copy causes hesitation for {audience} in {market}.",
                                        proposed_next_step="Confirm the missing detail internally and replace placeholder copy before publishing.",
                                        evidence_codes=["W1"],
                                    ).model_dump()
                                )
                            if not info["has_viewport"]:
                                observations.append(
                                    SpecialistObservation(
                                        agent="website",
                                        agent_label="Website",
                                        target_url=final_url,
                                        issue_code="MOBILE_VIEWPORT",
                                        component="page_head",
                                        priority="P1",
                                        priority_reason="Missing viewport meta breaks mobile usability directly.",
                                        owner="Web",
                                        suggested_title="Add responsive mobile viewport meta tag",
                                        observed_fact="No <meta name='viewport'> tag was detected on the primary page.",
                                        business_relevance=f"Mobile users in {audience} will encounter zoomed-out desktop layout.",
                                        proposed_next_step="Add <meta name='viewport' content='width=device-width, initial-scale=1'> and re-verify.",
                                        evidence_codes=["W1"],
                                    ).model_dump()
                                )
                            if info["repeated_link_texts"]:
                                observations.append(
                                    SpecialistObservation(
                                        agent="website",
                                        agent_label="Website",
                                        target_url=final_url,
                                        issue_code="REPEATED_LINK_TEXT",
                                        component="links",
                                        priority="P2",
                                        priority_reason="Clarifies scanability and accessibility of action links.",
                                        owner="Web",
                                        suggested_title="Make repeated link labels more descriptive",
                                        observed_fact=f"Repeated identical link texts detected: {', '.join(info['repeated_link_texts'][:4])}.",
                                        business_relevance=f"Distinct action labels help {audience} choose the right option quickly.",
                                        proposed_next_step="Include product, location, or action context inside repeated link labels.",
                                        evidence_codes=["W1"],
                                    ).model_dump()
                                )
                            if info["cta_count"] == 0 and info["form_count"] == 0:
                                observations.append(
                                    SpecialistObservation(
                                        agent="website",
                                        agent_label="Website",
                                        target_url=final_url,
                                        issue_code="CONVERSION_CTA",
                                        component="conversion_journey",
                                        priority="P1",
                                        priority_reason="Directly impacts ability to complete the stated business objective.",
                                        owner="Web",
                                        suggested_title="Add a clear primary call-to-action or form above the fold",
                                        observed_fact="No standard CTA keywords or HTML <form> elements were detected in static HTML.",
                                        business_relevance=f"Visitors need a visible next step aligned with '{objective[:80]}'.",
                                        proposed_next_step="Verify whether CTAs render via client JS; otherwise add a clear primary CTA button.",
                                        evidence_codes=["W1"],
                                    ).model_dump()
                                )
                            if not observations:
                                observations.append(
                                    SpecialistObservation(
                                        agent="website",
                                        agent_label="Website",
                                        target_url=final_url,
                                        issue_code="UX_BASELINE",
                                        component="primary_page",
                                        priority="P3",
                                        priority_reason="Baseline healthy HTML check; suggest verifying JS-rendered funnel steps.",
                                        owner="Web",
                                        suggested_title="Verify interactive conversion flow on mobile",
                                        observed_fact=f"Static HTML loaded cleanly with viewport meta, {info['nav_link_count']} nav links, and {info['cta_count']} CTA cue(s).",
                                        business_relevance="Confirms core structure is intact while flagging JS-only interactions for manual QA.",
                                        proposed_next_step="Test key forms/CTAs in a real mobile browser to confirm zero client-side friction.",
                                        evidence_codes=["W1"],
                                    ).model_dump()
                                )
                            summary_meta = info

                    elif specialist == "seo":
                        html, final_url = await safe_fetch_html(target_url, allowed_hosts)
                        info = _extract_seo_metrics(html, final_url)
                        tool_calls.append({"tool": "inspect_seo_page", "status": "ok", "duration_sec": round(time.monotonic() - t0, 3)})
                        evidence_list.append(
                            _make_evidence(
                                "SE1",
                                "live_fetch",
                                "Live SEO HTML audit",
                                "Metadata, headings & indexability",
                                final_url,
                                "<head> & heading outline",
                                f"Title ({info['title_length']} chars): '{info['title'][:80]}'. Meta description: {info['meta_description_present']} ({info['meta_description_length']} chars). Canonical: '{info['canonical_url'] or 'missing'}'. Robots: '{info['robots_directive']}'. H1 count: {info['h1_count']}. Images missing alt: {info['imgs_missing_alt']}/{info['img_count']}. Internal/External links: {info['internal_links']}/{info['external_links']}. JSON-LD schemas: {info['schema_blocks']}.",
                                "Freshly parsed HTML tags captured during this run. Search traffic and rankings require Google Search Console.",
                            )
                        )
                        if info["noindex"]:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="NOINDEX_BLOCK",
                                    component="indexability",
                                    priority="P1",
                                    priority_reason="Blocks organic search discovery directly.",
                                    owner="Web",
                                    suggested_title="Remove accidental noindex directive if page should rank",
                                    observed_fact=f"Robots meta directive contains 'noindex' ({info['robots_directive']}).",
                                    business_relevance=f"Search engines will exclude this page from results in {market}.",
                                    proposed_next_step="Confirm whether this page should be indexed; if yes, remove noindex immediately.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if not info["meta_description_present"]:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="META_DESCRIPTION",
                                    component="metadata",
                                    priority="P2",
                                    priority_reason="Search snippets influence click-through rate from organic listings.",
                                    owner="Content",
                                    suggested_title="Add a clear meta description tailored to target market",
                                    observed_fact="No <meta name='description'> content was detected on the primary page.",
                                    business_relevance=f"Helps {audience} in {market} understand the value proposition in search results.",
                                    proposed_next_step="Write a concise 140–155 character meta description reflecting the core offer.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if not info["canonical_url"]:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="CANONICAL_TAG",
                                    component="metadata",
                                    priority="P2",
                                    priority_reason="Prevents duplicate URL indexing across query parameters.",
                                    owner="Web",
                                    suggested_title="Add a self-referencing canonical URL tag",
                                    observed_fact="No <link rel='canonical'> element was found in <head>.",
                                    business_relevance="Helps consolidate ranking signals when tracking parameters like utm_source are used.",
                                    proposed_next_step="Add a self-referencing HTTPS canonical tag on indexable templates.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if info["h1_count"] != 1:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="H1_STRUCTURE",
                                    component="headings",
                                    priority="P2",
                                    priority_reason="Clear heading hierarchy improves comprehension and accessibility.",
                                    owner="Content",
                                    suggested_title="Standardize primary page to a single clear H1 heading",
                                    observed_fact=f"Detected {info['h1_count']} <h1> element(s) on the page.",
                                    business_relevance=f"Makes the primary topic immediately obvious to {audience} and crawlers.",
                                    proposed_next_step="Ensure one descriptive H1 states the core offering and move sub-titles to H2/H3.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if info["imgs_missing_alt"] > 0:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="IMAGE_ALT",
                                    component="accessibility_seo",
                                    priority="P3",
                                    priority_reason="Accessibility and image search best practice.",
                                    owner="Content",
                                    suggested_title="Add descriptive alt text to images",
                                    observed_fact=f"{info['imgs_missing_alt']} of {info['img_count']} <img> tag(s) lack alt text.",
                                    business_relevance="Improves accessibility for screen-reader visitors and image indexing.",
                                    proposed_next_step="Add concise alt descriptions for meaningful content images.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if info["faq_verify_hits"] > 0:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="VISIT_INFO",
                                    component="page_copy",
                                    priority="P1",
                                    priority_reason="Unresolved verification markers directly harm visitor trust.",
                                    owner="Content",
                                    suggested_title="Resolve unverified placeholder text on primary page",
                                    observed_fact=f"Detected {info['faq_verify_hits']} '[verify' marker(s) in page copy.",
                                    business_relevance="Unconfirmed details reduce visitor confidence before taking action.",
                                    proposed_next_step="Confirm details with the client and update the copy.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        if not observations:
                            observations.append(
                                SpecialistObservation(
                                    agent="seo",
                                    agent_label="SEO",
                                    target_url=final_url,
                                    issue_code="SEO_BASELINE",
                                    component="metadata",
                                    priority="P3",
                                    priority_reason="Core HTML SEO tags passed; rankings need Search Console data.",
                                    owner="Content",
                                    suggested_title="Connect Google Search Console for real keyword & click data",
                                    observed_fact=f"Title, meta description, canonical, single H1, and indexability passed on {final_url}.",
                                    business_relevance="Technical baseline is healthy; actual search performance requires GSC access.",
                                    proposed_next_step="Authorize read-only Google Search Console access for impression/click benchmarks.",
                                    evidence_codes=["SE1"],
                                ).model_dump()
                            )
                        summary_meta = info

                    elif specialist == "competitors":
                        if not comp_url:
                            return {
                                "status": "failed",
                                "attempts": attempts,
                                "measured_duration_sec": round(time.monotonic() - started, 3),
                                "error_code": "MISSING_BENCHMARK_URL",
                                "error_message": "No approved competitor URL was supplied for side-by-side comparison.",
                                "tool_calls": [{"tool": "compare_benchmark", "status": "skipped_missing_url", "duration_sec": 0.0}],
                                "evidence": [],
                                "observations": [],
                                "metadata": {},
                            }
                        c_html, c_final = await safe_fetch_html(target_url, allowed_hosts)
                        b_html, b_final = await safe_fetch_html(comp_url, allowed_hosts)
                        c_info = _extract_website_metrics(c_html, c_final)
                        b_info = _extract_website_metrics(b_html, b_final)
                        tool_calls.append({"tool": "compare_benchmark", "status": "ok", "duration_sec": round(time.monotonic() - t0, 3)})
                        evidence_list.append(
                            _make_evidence(
                                "C1",
                                "live_fetch",
                                "Live client snapshot",
                                "Client primary page",
                                c_final,
                                "Client comparison baseline",
                                f"Client '{c_info['title'][:60]}': {c_info['cta_count']} CTAs, {c_info['form_count']} forms, {c_info['nav_link_count']} nav links, {c_info['word_count']} words.",
                                "Fresh read-only HTML fetched during this run. No traffic or revenue figures inferred.",
                            )
                        )
                        evidence_list.append(
                            _make_evidence(
                                "C2",
                                "live_fetch",
                                "Live competitor snapshot",
                                "Approved benchmark page",
                                b_final,
                                "Competitor comparison",
                                f"Benchmark '{b_info['title'][:60]}': {b_info['cta_count']} CTAs, {b_info['form_count']} forms, {b_info['nav_link_count']} nav links, {b_info['word_count']} words.",
                                "Public benchmark page comparison only. Competitor revenue/traffic remain unavailable.",
                            )
                        )
                        diff_parts = []
                        if b_info["cta_count"] > c_info["cta_count"]:
                            diff_parts.append(f"benchmark exposes more CTA cues ({b_info['cta_count']} vs {c_info['cta_count']})")
                        if b_info["form_count"] > c_info["form_count"]:
                            diff_parts.append(f"benchmark includes {b_info['form_count']} HTML form(s) vs {c_info['form_count']}")
                        if c_info["has_viewport"] is False and b_info["has_viewport"] is True:
                            diff_parts.append("benchmark sets a mobile viewport meta while client does not")
                        fact_txt = (
                            f"Compared {c_final} vs {b_final}: " + ("; ".join(diff_parts) if diff_parts else f"similar static structure ({c_info['cta_count']} vs {b_info['cta_count']} CTA cues).")
                        )
                        observations.append(
                            SpecialistObservation(
                                agent="competitors",
                                agent_label="Competitors",
                                target_url=c_final,
                                issue_code="COMP_BENCHMARK",
                                component="positioning",
                                priority="P2",
                                priority_reason="Actionable UX/positioning experiment grounded in approved public benchmark.",
                                owner="Web",
                                suggested_title="Test one high-clarity benchmark pattern on client landing page",
                                observed_fact=fact_txt,
                                business_relevance=f"Helps {audience} in {market} evaluate {name_from_url(c_final)} clearly against alternatives.",
                                proposed_next_step="Review the side-by-side HTML snapshot and test one comparable CTA or structural improvement.",
                                evidence_codes=["C1", "C2"],
                            ).model_dump()
                        )
                        summary_meta = {"client_page": c_info, "benchmark_page": b_info}

                return {
                    "status": "succeeded",
                    "attempts": attempts,
                    "measured_duration_sec": round(time.monotonic() - started, 3),
                    "error_code": None,
                    "error_message": None,
                    "tool_calls": tool_calls,
                    "evidence": evidence_list,
                    "observations": observations,
                    "metadata": summary_meta,
                }

        except Exception as exc:
            dur = round(time.monotonic() - t0, 3)
            last_error_code = type(exc).__name__.upper()
            last_error_msg = str(exc)[:300]
            tool_calls.append({"tool": f"{specialist}_attempt_{attempts}", "status": "error", "error": last_error_code, "duration_sec": dur})
            temp = _is_temporary_error(exc)
            if temp and attempts <= max_retries:
                await asyncio.sleep(0.5 * attempts)
                continue
            break

    return {
        "status": "failed",
        "attempts": attempts,
        "measured_duration_sec": round(time.monotonic() - started, 3),
        "error_code": last_error_code or "TOOL_FAILED",
        "error_message": last_error_msg or f"{specialist.title()} check failed.",
        "tool_calls": tool_calls,
        "evidence": [],
        "observations": [],
        "metadata": {},
    }


def name_from_url(url: str) -> str:
    return (urlparse(url).hostname or url).replace("www.", "")
