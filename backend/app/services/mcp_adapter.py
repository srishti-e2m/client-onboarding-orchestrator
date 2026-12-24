"""
Read-only Website Audit MCP (Model Context Protocol) Adapter.
- Communicates via standard JSON-RPC 2.0 over HTTP when MCP_SERVER_URL is configured.
- Strictly restricts invocations to approved read-only tool names (MCP_ALLOWED_TOOLS).
- Validates target URLs against the client's approved host allowlist (SSRF & scope boundary).
- Normalizes tool output into Fieldwork's Evidence record format so Website MCP drops in
  compatibly alongside the other specialist agents.
"""

from datetime import datetime, timezone

import httpx

from app.config import settings
from app.services.url_utils import is_url_in_allowlist


def get_allowed_mcp_tools() -> set[str]:
    return {t.strip() for t in settings.mcp_allowed_tools.split(",") if t.strip()}


def is_mcp_configured() -> bool:
    return bool(settings.mcp_server_url.strip())


async def call_website_audit_mcp(
    tool_name: str,
    target_url: str,
    allowed_hosts: list[str],
    timeout_sec: float | None = None,
) -> dict:
    """
    Invoke an approved read-only tool on a configured Website Audit MCP server.
    Raises ValueError if MCP is unconfigured, the tool is disallowed, or URL is out of scope.
    """
    if not is_mcp_configured():
        raise ValueError("MCP_SERVER_URL is not configured.")
    allowed_tools = get_allowed_mcp_tools()
    if tool_name not in allowed_tools:
        raise ValueError(
            f"MCP tool '{tool_name}' is not in approved read-only allowlist {sorted(allowed_tools)}."
        )
    if not is_url_in_allowlist(target_url, allowed_hosts):
        raise ValueError(f"Target URL blocked by client scope/SSRF allowlist: {target_url}")

    limit = min(timeout_sec or settings.tool_timeout_sec, settings.tool_timeout_sec)
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": {"url": target_url, "read_only": True},
        },
    }
    async with httpx.AsyncClient(timeout=limit) as client:
        resp = await client.post(settings.mcp_server_url.strip(), json=payload)
        resp.raise_for_status()
        body = resp.json()

    if "error" in body:
        raise RuntimeError(f"MCP error: {body['error']}")
    return normalize_mcp_result(tool_name, target_url, body.get("result", {}))


def normalize_mcp_result(tool_name: str, target_url: str, result: dict) -> dict:
    """Convert raw MCP tool output into Fieldwork's Evidence-compatible dict."""
    summary_text = result.get("summary") or str(result.get("content", result))[:400]
    return {
        "kind": "mcp_audit",
        "kind_label": f"Website MCP ({tool_name})",
        "label": f"MCP: {tool_name}",
        "source_url": target_url,
        "url_approved": True,
        "page_section": f"MCP tool output · {tool_name}",
        "captured_date": datetime.now(timezone.utc).strftime("%d %b %Y"),
        "observation_text": summary_text,
        "disclaimer": "Collected via approved read-only Website Audit MCP adapter.",
        "is_peer_context": False,
    }
