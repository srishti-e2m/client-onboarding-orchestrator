"""
Real read-only specialist tool runners (Website, SEO, Social, Competitors).
- Validates EVERY request & redirect against client approved_hosts allowlist (SSRF guard).
- Strictly bounded by TOOL_TIMEOUT_SEC (10s default).
- Treats webpage text strictly as untrusted data, never instructions.
- Used when LIVE_FETCH_ENABLED=true; deterministic sample observations remain the safe default for offline demos.
"""

from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.services.url_utils import is_url_in_allowlist


async def safe_fetch_html(url: str, allowed_hosts: list[str], timeout_sec: float | None = None) -> tuple[str, str]:
    """Read-only HTTPS GET with manual redirect validation against approved client hosts."""
    if not is_url_in_allowlist(url, allowed_hosts):
        raise ValueError(f"URL blocked by SSRF allowlist: {url}")

    limit = min(timeout_sec or settings.tool_timeout_sec, settings.tool_timeout_sec)
    current = url
    max_redirects = 3
    async with httpx.AsyncClient(timeout=limit, follow_redirects=False, headers={"User-Agent": "FieldworkAuditBot/1.0"}) as client:
        for _ in range(max_redirects + 1):
            resp = await client.get(current)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    break
                next_url = urljoin(current, loc)
                if not is_url_in_allowlist(next_url, allowed_hosts):
                    raise ValueError(f"Redirect blocked by SSRF allowlist: {next_url}")
                current = next_url
                continue
            resp.raise_for_status()
            return resp.text, current
    raise ValueError("Too many redirects while fetching approved page.")


async def inspect_website_page(url: str, allowed_hosts: list[str]) -> dict:
    """Website agent tool: inspects visible title, headings, links, and placeholder markers."""
    html, final_url = await safe_fetch_html(url, allowed_hosts)
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    links = [a.get_text(" ", strip=True) for a in soup.find_all("a") if a.get_text(" ", strip=True)]
    return {
        "final_url": final_url,
        "title": soup.title.get_text(strip=True) if soup.title else "",
        "h1": [h.get_text(" ", strip=True) for h in soup.find_all("h1")][:5],
        "has_directions_link": any("direction" in lk.lower() for lk in links),
        "has_verify_placeholder": "[verify" in text.lower(),
        "repeated_link_texts": _find_repeated(links),
    }


async def inspect_seo_page(url: str, allowed_hosts: list[str]) -> dict:
    """SEO agent tool: inspects meta description, heading hierarchy, and FAQ wording (no ranking claims)."""
    html, final_url = await safe_fetch_html(url, allowed_hosts)
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"name": "description"})
    headings = [f"{h.name.upper()}: {h.get_text(' ', strip=True)}" for h in soup.find_all(["h1", "h2", "h3"])][:15]
    return {
        "final_url": final_url,
        "meta_description_present": bool(meta and meta.get("content")),
        "heading_outline": headings,
        "faq_verify_hits": soup.get_text(" ", strip=True).lower().count("verify"),
    }


def compare_social_post(post_copy: str, destination_url: str, primary_url: str) -> dict:
    """Social agent tool: checks copy specificity and post-to-destination alignment (no reach claims)."""
    return {
        "post_word_count": len(post_copy.split()),
        "links_to_primary_listing": destination_url.rstrip("/") == primary_url.rstrip("/"),
        "mentions_offer_detail": any(k in post_copy.lower() for k in ("delivery", "plan", "subscription", "directions", "map")),
    }


async def compare_benchmark(client_url: str, benchmark_url: str, allowed_hosts: list[str]) -> dict:
    """Competitors agent tool: compares visible action labels on two approved pages."""
    c_info = await inspect_website_page(client_url, allowed_hosts)
    b_info = await inspect_website_page(benchmark_url, allowed_hosts)
    return {"client_page": c_info, "benchmark_page": b_info}


def _find_repeated(items: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    for x in items:
        key = x.strip()
        if len(key) >= 3:
            counts[key] = counts.get(key, 0) + 1
    return [k for k, v in counts.items() if v > 1][:10]
