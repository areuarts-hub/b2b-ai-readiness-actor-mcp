"""Automated unit & integration tests for B2B AI-Readiness Actor + MCP Server."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from src.cli import format_markdown_report
from src.extractor import (
    analyze_business_site,
    compute_ai_opportunity,
    parse_html_signals,
    validate_public_url,
)
from src.main import PPE_EVENT_LEAD_ANALYZED, run_actor_with_sdk
from src.mcp_server import batch_rank_b2b_leads

SAMPLE_RESTAURANT_HTML = """
<!DOCTYPE html>
<html lang="es-MX">
<head>
  <title>Asador Sierra Norte — Cortes y Tacos en Monterrey</title>
  <meta name="description" content="Restaurante de cortes al carbón y eventos privados." />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <script async src="https://connect.facebook.net/en_US/fbevents.js"></script>
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Restaurant",
    "name": "Asador Sierra Norte",
    "telephone": "+52 81 1234 5678",
    "priceRange": "$$",
    "servesCuisine": "Mexicana",
    "address": {
      "@type": "PostalAddress",
      "streetAddress": "Av. Garza Sada 1200",
      "addressLocality": "Monterrey",
      "addressRegion": "NL",
      "addressCountry": "MX"
    },
    "aggregateRating": {
      "@type": "AggregateRating",
      "ratingValue": "4.8",
      "reviewCount": "312"
    }
  }
  </script>
</head>
<body>
  <h1>Asador Sierra Norte — Tradición al Carbón</h1>
  <p>Reserva tu mesa para grupos y eventos empresariales en Monterrey todos los días.</p>
  <img src="/assets/logo@2x.png" alt="logo" />
  <a href="https://www.ubereats.com/mx/store/asador-sierra">Pide en Uber Eats</a>
  <a href="https://www.rappi.com.mx/restaurantes/asador-sierra">Pide en Rappi</a>
  <a href="https://instagram.com/asadorsierranorte">Síguenos en Instagram</a>
  <a href="/contacto">Contacto y Eventos</a>
</body>
</html>
"""

SAMPLE_CONTACT_SUBPAGE_HTML = """
<!DOCTYPE html>
<html lang="es-MX">
<head><title>Contacto — Asador Sierra Norte</title></head>
<body>
  <h2>Escríbenos para cotizaciones y facturación</h2>
  <p>Correo de eventos: eventos@asadorsierranorte.mx y user@sentry.io</p>
  <a href="https://wa.me/5218112345678?text=Hola">WhatsApp Directo</a>
  <a href="mailto:facturas@asadorsierranorte.mx">Facturación</a>
</body>
</html>
"""


def test_ssrf_protection_blocks_private_and_local_targets() -> None:
    assert validate_public_url("asadorsierranorte.mx") == "https://asadorsierranorte.mx"
    for bad in [
        "http://localhost:8080/admin",
        "http://127.0.0.1:27201/mcp",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.50/config",
        "http://10.0.0.5/internal",
        "file:///etc/passwd",
        "",
    ]:
        with pytest.raises(ValueError):
            validate_public_url(bad)


def test_parse_html_signals_extracts_schema_stack_and_filters_junk_emails() -> None:
    sig = parse_html_signals(
        SAMPLE_RESTAURANT_HTML + '<p>ventas@asadorsierranorte.mx logo@2x.png test@example.com</p>',
        "https://asadorsierranorte.mx",
    )
    assert sig["business_name"] == "Asador Sierra Norte"
    assert "Restaurant" in sig["json_ld_types"]
    assert sig["schema_org"]["address"] == "Av. Garza Sada 1200, Monterrey, NL, MX"
    assert sig["schema_org"]["rating"]["value"] == "4.8"
    assert "+528112345678" in sig["phones"]
    assert sig["emails"] == ["ventas@asadorsierranorte.mx"]
    assert "Uber Eats" in sig["detected_stack"]
    assert "Rappi" in sig["detected_stack"]
    assert "Meta Pixel" in sig["detected_stack"]
    assert sig["social_links"]["instagram"] == ["https://instagram.com/asadorsierranorte"]
    assert "https://asadorsierranorte.mx/contacto" in sig["internal_contact_urls"]


def test_ai_opportunity_scoring_identifies_high_value_gaps() -> None:
    sig = parse_html_signals(SAMPLE_RESTAURANT_HTML, "https://asadorsierranorte.mx")
    opp = compute_ai_opportunity(sig)
    # No WhatsApp/live chat on main page (+30) + Meta Pixel without chat (+20)
    # + Phone without booking (+15) + Hospitality (+15) + No FAQPage (+10) + No llms.txt (+10) = 100
    assert opp["ai_opportunity_score"] >= 80
    assert opp["opportunity_tier"] == "HIGH"
    assert len(opp["pitch_hooks"]) >= 3


@pytest.mark.asyncio
async def test_analyze_business_site_merges_contact_subpages_via_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/llms.txt":
            return httpx.Response(404)
        if request.url.path == "/contacto":
            return httpx.Response(200, text=SAMPLE_CONTACT_SUBPAGE_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, text=SAMPLE_RESTAURANT_HTML, headers={"content-type": "text/html"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as mock_client:
        result = await analyze_business_site(
            "https://asadorsierranorte.mx",
            crawl_contact_pages=True,
            client=mock_client,
        )

    assert result["ok"] is True
    assert result["chargeable"] is True
    assert "https://wa.me/5218112345678?text=Hola" in result["whatsapp_links"]
    assert "eventos@asadorsierranorte.mx" in result["emails"]
    assert "facturas@asadorsierranorte.mx" in result["emails"]
    assert len(result["crawled_pages"]) == 2
    md = format_markdown_report(result)
    assert "Asador Sierra Norte" in md


@pytest.mark.asyncio
async def test_apify_ppe_never_charges_on_failed_or_blocked_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Critical Apify Store PPE requirement: failed/404/SSRF URLs must NEVER charge the user."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "broken-site.test" in str(request.url):
            return httpx.Response(503, text="Service Unavailable")
        if request.url.path == "/llms.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=SAMPLE_RESTAURANT_HTML, headers={"content-type": "text/html"})

    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("src.main.httpx.AsyncClient", mock_client_factory)

    class FakeLog:
        def info(self, msg: str) -> None: pass
        def warning(self, msg: str) -> None: pass

    class FakeActor:
        log = FakeLog()
        pushed: list[tuple[list[dict[str, Any]], str | None]] = []
        kv: dict[str, Any] = {}

        async def __aenter__(self) -> "FakeActor":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get_input(self) -> dict[str, Any]:
            return {
                "urls": [
                    "https://asadorsierranorte.mx",
                    "https://broken-site.test",
                    "http://127.0.0.1:8000/private",
                ],
                "crawlContactPages": False,
            }

        async def push_data(self, items: list[dict[str, Any]], charged_event_name: str | None = None) -> None:
            self.pushed.append((items, charged_event_name))

        async def set_value(self, key: str, value: Any) -> None:
            self.kv[key] = value

    fake_actor = FakeActor()
    summary = await run_actor_with_sdk(fake_actor)

    assert summary["processed"] == 3
    assert summary["charged"] == 1
    assert summary["failed"] == 2
    assert len(fake_actor.pushed) == 1
    assert fake_actor.pushed[0][1] == PPE_EVENT_LEAD_ANALYZED
    assert fake_actor.pushed[0][0][0]["business_name"] == "Asador Sierra Norte"


@pytest.mark.asyncio
async def test_mcp_batch_rank_b2b_leads_sorts_highest_opportunity_first(monkeypatch: pytest.MonkeyPatch) -> None:
    high_opp_html = SAMPLE_RESTAURANT_HTML
    low_opp_html = """
    <html lang="en">
      <head>
        <title>Modern SaaS Co</title>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <script src="https://widget.intercom.io/widget/abc"></script>
        <script type="application/ld+json">{"@type": ["Organization", "FAQPage"], "name": "Modern SaaS Co"}</script>
      </head>
      <body>
        <h1>Modern SaaS Co</h1>
        <p>Automated platform with live chat, llms.txt, and instant scheduling.</p>
        <a href="/llms.txt">LLMs</a>
        <a href="https://calendly.com/modern-saas/demo">Book Demo</a>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if "high-gap.test" in str(request.url):
            return httpx.Response(200, text=high_opp_html)
        return httpx.Response(200, text=low_opp_html)

    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("src.mcp_server.httpx.AsyncClient", mock_client_factory)

    ranked = await batch_rank_b2b_leads(["https://low-gap.test", "https://high-gap.test"])
    assert ranked["valid_leads_count"] == 2
    assert ranked["ranked_leads"][0]["business_name"] == "Asador Sierra Norte"
    assert (
        ranked["ranked_leads"][0]["ai_opportunity_score"]
        > ranked["ranked_leads"][1]["ai_opportunity_score"]
    )
