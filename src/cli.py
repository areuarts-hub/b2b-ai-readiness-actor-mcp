"""Local CLI for auditing prospect websites in 3 seconds before sending a proposal.

Usage:
  uv run python -m src.cli https://example-business.com --format markdown
"""

from __future__ import annotations

import argparse
import asyncio
import json

from src.extractor import analyze_business_site


def format_markdown_report(res: dict) -> str:
    if not res.get("ok"):
        return f"## ❌ Failed to audit `{res.get('url')}`\n- **Reason:** {res.get('error')}\n"

    lines = [
        f"## 🎯 {res['business_name']} (`{res['url']}`)",
        f"- **AI Automation Opportunity Score:** **{res['ai_opportunity_score']}/100** (`{res['opportunity_tier']}`)",
        f"- **WhatsApp:** {', '.join(res['whatsapp_links']) or 'None detected'}",
        f"- **Emails:** {', '.join(res['emails']) or 'None detected'}",
        f"- **Phones:** {', '.join(res['phones']) or 'None detected'}",
        f"- **Detected Stack:** {', '.join(res['detected_stack']) or 'Plain HTML / Custom'}",
        f"- **Schema.org Entities:** {', '.join(res['json_ld_types']) or 'None'} | **`llms.txt`:** {res['has_llms_txt']}",
        "\n### 🔍 Detected Automation Gaps",
    ]
    for g in res.get("automation_gaps") or ["Well-optimized digital stack"]:
        lines.append(f"- {g}")

    lines.append("\n### 💡 Recommended Sales / Automation Hooks")
    for h in res.get("pitch_hooks") or ["Offer custom MCP internal tooling integration"]:
        lines.append(f"- {h}")

    return "\n".join(lines) + "\n"


async def _run(urls: list[str], fmt: str, crawl_sub: bool) -> None:
    results = []
    for u in urls:
        results.append(await analyze_business_site(u, crawl_contact_pages=crawl_sub))

    if fmt == "json":
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        for r in results:
            print(format_markdown_report(r))


def main() -> None:
    parser = argparse.ArgumentParser(description="B2B Lead & AI-Readiness Website Auditor")
    parser.add_argument("urls", nargs="+", help="One or more public business URLs")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--no-subpages", action="store_true", help="Only inspect the landing page")
    args = parser.parse_args()
    asyncio.run(_run(args.urls, args.format, not args.no_subpages))


if __name__ == "__main__":
    main()
