"""URL normalization for deterministic deduplication and SSRF domain allowlist checks."""

import ipaddress
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "msclkid",
    "ref",
    "mc_cid",
    "mc_eid",
}


def is_valid_https_url(raw: str) -> bool:
    if not raw or not isinstance(raw, str):
        return False
    try:
        parsed = urlparse(raw.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    # Block literal private/loopback/link-local IPs
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        pass
    return True


def normalize_url(raw: str) -> str:
    """Lowercase host, remove fragment & tracking query params, keep meaningful params sorted."""
    parsed = urlparse(raw.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = (parsed.hostname or "").lower()
    if parsed.port and parsed.port not in (80, 443):
        netloc = f"{netloc}:{parsed.port}"
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    kept.sort(key=lambda pair: (pair[0], pair[1]))
    path = parsed.path
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return urlunparse((scheme, netloc, path, "", urlencode(kept, doseq=True), ""))


def extract_host(raw: str) -> str:
    return (urlparse(raw.strip()).hostname or "").lower()


def is_url_in_allowlist(raw: str, allowed_hosts: list[str]) -> bool:
    """SSRF & scope validation: reject non-HTTPS, private IPs, and hosts outside approved scope."""
    if not is_valid_https_url(raw):
        return False
    host = extract_host(raw)
    normalized = {h.lower().strip() for h in allowed_hosts if h}
    return host in normalized
