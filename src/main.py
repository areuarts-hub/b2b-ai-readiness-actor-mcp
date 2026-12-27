"""Apify Store Pay-Per-Event (PPE) Actor entrypoint.

Monetization Events to configure in Apify Console -> Monetization (Pay per event):
  - Event name: `lead-analyzed`
    Suggested price: $0.015 - $0.03 USD per successfully analyzed business domain
    (You keep 80% revenue share; failed/unreachable URLs are NEVER charged!)
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from src.extractor import DEFAULT_HEADERS, analyze_business_site

PPE_EVENT_LEAD_ANALYZED = "lead-analyzed"


async def run_actor_with_sdk(actor_cls: Any) -> dict[str, Any]:
    """Execute the Apify Actor lifecycle with strict zero-charge-on-failure PPE billing."""
    async with actor_cls:
        actor_input = await actor_cls.get_input() or {}
        raw_urls: list[str] = actor_input.get("urls") or []
        crawl_contact = bool(actor_input.get("crawlContactPages", True))
        max_subpages = int(actor_input.get("maxContactPagesPerSite", 2))
        timeout_secs = int(actor_input.get("timeoutSecs", 15))
        max_md_chars = int(actor_input.get("maxMarkdownChars", 2500))

        if not raw_urls:
            actor_cls.log.warning("No URLs provided in input (`urls` list is empty). Exiting without charge.")
            summary = {"processed": 0, "charged": 0, "failed": 0, "failures": []}
            await actor_cls.set_value("SUMMARY", summary)
            return summary

        charged_count = 0
        failures: list[dict[str, Any]] = []

        async with httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
            timeout=httpx.Timeout(timeout_secs),
        ) as client:
            for raw_url in raw_urls:
                actor_cls.log.info(f"Auditing business URL: {raw_url}")
                result = await analyze_business_site(
                    raw_url,
                    crawl_contact_pages=crawl_contact,
                    max_contact_pages=max_subpages,
                    timeout_secs=timeout_secs,
                    max_markdown_chars=max_md_chars,
                    client=client,
                )

                # Strict PPE guardrail: NEVER bill the user or AI agent for failed/empty extractions
                if result.get("ok") and result.get("chargeable"):
                    await actor_cls.push_data(
                        [result],
                        charged_event_name=PPE_EVENT_LEAD_ANALYZED,
                    )
                    charged_count += 1
                    actor_cls.log.info(
                        f"OK [{result['business_name']}] Score={result['ai_opportunity_score']}/100 "
                        f"(charged `{PPE_EVENT_LEAD_ANALYZED}`)"
                    )
                else:
                    failures.append(
                        {
                            "url": raw_url,
                            "error": result.get("error", "Empty or unparseable page"),
                            "http_status": result.get("http_status"),
                        }
                    )
                    actor_cls.log.warning(
                        f"SKIP CHARGE [{raw_url}]: {result.get('error', 'Empty page')}"
                    )

        summary = {
            "processed": len(raw_urls),
            "charged": charged_count,
            "failed": len(failures),
            "failures": failures,
        }
        await actor_cls.set_value("SUMMARY", summary)
        actor_cls.log.info(f"Run complete: {charged_count} charged, {len(failures)} failed (0 charged).")
        return summary


async def main() -> None:
    from apify import Actor

    await run_actor_with_sdk(Actor)


if __name__ == "__main__":
    asyncio.run(main())
