"""Standalone Model Context Protocol (MCP) Server for Claude Code, Cursor & Antigravity.

Register locally in Claude Code:
  claude mcp add b2b-ai-readiness -- uv --directory "/Users/frontera/Proyectos/Segundo Cebrero - Mac/activos-ia/b2b-ai-readiness-actor-mcp" run python -m src.mcp_server
"""

from __future__ import annotations

from typing import Any

import httpx
try:
    from mcp.server.mcpserver import MCPServer as _MCPServerCls  # mcp >= 2.0
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServerCls  # mcp 1.x fallback

from src.extractor import DEFAULT_HEADERS, analyze_business_site

mcp = _MCPServerCls("b2b-ai-readiness")


@mcp.tool()
async def analyze_business_website(
    url: str,
    crawl_contact_pages: bool = True,
    max_markdown_chars: int = 2500,
) -> dict[str, Any]:
    """Audit a public business URL for contacts, WhatsApp/Telegram links, Schema.org, tech stack, and AI automation gaps (0-100 score)."""
    return await analyze_business_site(
        url,
        crawl_contact_pages=crawl_contact_pages,
        max_markdown_chars=max_markdown_chars,
    )


@mcp.tool()
async def batch_rank_b2b_leads(
    urls: list[str],
    crawl_contact_pages: bool = False,
) -> dict[str, Any]:
    """Audit up to 25 public business URLs and rank them by highest AI Automation Opportunity Score (best sales leads first)."""
    capped_urls = (urls or [])[:25]
    leads: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    async with httpx.AsyncClient(
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(12.0),
    ) as client:
        for u in capped_urls:
            res = await analyze_business_site(
                u,
                crawl_contact_pages=crawl_contact_pages,
                max_contact_pages=1 if crawl_contact_pages else 0,
                max_markdown_chars=900,
                client=client,
            )
            if res.get("ok"):
                leads.append(res)
            else:
                errors.append({"url": u, "error": res.get("error")})

    leads.sort(key=lambda item: item.get("ai_opportunity_score", 0), reverse=True)
    return {
        "total_requested": len(capped_urls),
        "valid_leads_count": len(leads),
        "errors_count": len(errors),
        "ranked_leads": leads,
        "errors": errors,
    }


if __name__ == "__main__":
    mcp.run()
