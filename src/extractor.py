"""Core deterministic HTML & Schema.org B2B AI-Readiness extractor.

Zero external LLM calls required -> fast, deterministic, zero hallucination,
and ~100% gross margin per Apify Pay-Per-Event execution.
"""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; B2BAIReadinessAuditor/1.0; +https://apify.com)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,15}\b")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,18}\d)")

JUNK_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "domain.com",
    "email.com",
    "sentry.io",
    "sentry.wixpress.com",
    "wixpress.com",
    "cloudflare.com",
}
JUNK_EMAIL_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".css",
    ".js",
    ".woff",
    ".woff2",
)

CONTACT_PATH_HINTS = (
    "contact",
    "contacto",
    "about",
    "nosotros",
    "quienes-somos",
    "menu",
    "carta",
    "pricing",
    "precios",
    "ubicacion",
    "sucursales",
)

TECH_SIGNATURES: list[tuple[str, tuple[str, ...]]] = [
    ("WhatsApp Widget", ("wa.me/", "api.whatsapp.com", "whatsapp.com/send", "wati.io", "elfsight.com/whatsapp")),
    ("Intercom", ("widget.intercom.io", "intercomSettings")),
    ("Crisp Chat", ("client.crisp.chat", "CRISP_WEBSITE_ID")),
    ("Tidio Chat", ("code.tidio.co",)),
    ("Zendesk", ("static.zdassets.com", "zendesk.com/embeddable")),
    ("Drift", ("js.driftt.com",)),
    ("HubSpot", ("js.hs-scripts.com", "hsforms.net", "hubspot.com")),
    ("Kommo CRM", ("kommo.com", "amoforms")),
    ("ManyChat", ("manychat.com", "mcwidget")),
    ("Calendly", ("calendly.com/",)),
    ("Cal.com", ("cal.com/",)),
    ("Shopify", ("cdn.shopify.com", "Shopify.theme")),
    ("WooCommerce", ("woocommerce", "wc-blocks")),
    ("Stripe", ("js.stripe.com", "checkout.stripe.com")),
    ("MercadoPago", ("mercadopago.com", "sdk.mercadopago.com")),
    ("Uber Eats", ("ubereats.com",)),
    ("Rappi", ("rappi.com",)),
    ("DiDi Food", ("didi-food.com", "didiglobal.com")),
    ("DoorDash", ("doordash.com",)),
    ("Toast POS", ("toasttab.com",)),
    ("Square", ("squareup.com", "square.site")),
    ("Fudo POS", ("fu.do", "fudo")),
    ("OpenTable", ("opentable.com",)),
    ("Google Tag Manager", ("googletagmanager.com/gtm.js", "gtag/js")),
    ("Meta Pixel", ("connect.facebook.net", "fbevents.js")),
]

SOCIAL_PLATFORMS: dict[str, tuple[str, ...]] = {
    "instagram": ("instagram.com/",),
    "facebook": ("facebook.com/", "fb.com/"),
    "tiktok": ("tiktok.com/@", "tiktok.com/"),
    "linkedin": ("linkedin.com/company/", "linkedin.com/in/"),
    "x_twitter": ("x.com/", "twitter.com/"),
    "youtube": ("youtube.com/", "youtu.be/"),
}

BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}


def validate_public_url(raw_url: str) -> str:
    """Normalize and validate a public HTTP(S) URL, blocking SSRF private targets."""
    if not raw_url or not isinstance(raw_url, str):
        raise ValueError("URL must be a non-empty string.")
    cleaned = raw_url.strip()
    if not cleaned.startswith(("http://", "https://")):
        cleaned = "https://" + cleaned

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")

    host = (parsed.hostname or "").lower().strip(".")
    if not host or host in BLOCKED_HOSTS or host.endswith((".local", ".internal")):
        raise ValueError(f"Blocked non-public host: {host or '<empty>'}")

    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
        ):
            raise ValueError(f"Blocked private/reserved IP address: {host}")
    except ValueError as exc:
        if "Blocked" in str(exc):
            raise
        # Hostname is a domain name, not an IP literal.
        if "." not in host:
            raise ValueError(f"Invalid public domain name: {host}") from exc

    return cleaned


def _clean_email(candidate: str) -> str | None:
    email = unquote(candidate).strip().lower().rstrip(".,;:")
    if any(email.endswith(ext) for ext in JUNK_EMAIL_EXTENSIONS):
        return None
    parts = email.split("@")
    if len(parts) != 2:
        return None
    local, domain = parts
    if not local or domain in JUNK_EMAIL_DOMAINS or ".." in email:
        return None
    return email


def _clean_phone(candidate: str) -> str | None:
    raw = unquote(candidate).strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 8 or len(digits) > 15:
        return None
    # Filter obvious date patterns like 2026-12-25
    if re.fullmatch(r"20\d{2}[01]\d[0-3]\d", digits):
        return None
    prefix = "+" if raw.startswith("+") else ""
    return f"{prefix}{digits}"


def _flatten_json_ld(node: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if "@graph" in node and isinstance(node["@graph"], list):
            for sub in node["@graph"]:
                items.extend(_flatten_json_ld(sub))
        else:
            items.append(node)
    elif isinstance(node, list):
        for sub in node:
            items.extend(_flatten_json_ld(sub))
    return items


def parse_html_signals(html_text: str, base_url: str, max_markdown_chars: int = 2500) -> dict[str, Any]:
    """Deterministically extract contacts, Schema.org, tech stack, and clean Markdown from HTML."""
    soup = BeautifulSoup(html_text or "", "html.parser")

    title = (soup.title.string.strip() if soup.title and soup.title.string else "")
    meta_desc = ""
    desc_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if desc_tag and desc_tag.get("content"):
        meta_desc = str(desc_tag["content"]).strip()

    og_site_name = ""
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    if og_site and og_site.get("content"):
        og_site_name = str(og_site["content"]).strip()

    lang = ""
    if soup.html and soup.html.get("lang"):
        lang = str(soup.html.get("lang")).strip()

    has_viewport = bool(soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)}))

    # 1. JSON-LD / Schema.org extraction
    json_ld_types: list[str] = []
    schema_summary: dict[str, Any] = {}
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_json = script.string or script.get_text() or ""
        if not raw_json.strip():
            continue
        try:
            parsed_ld = json.loads(raw_json)
        except Exception:
            continue
        for obj in _flatten_json_ld(parsed_ld):
            t = obj.get("@type")
            t_list = t if isinstance(t, list) else ([t] if t else [])
            for t_name in t_list:
                if isinstance(t_name, str) and t_name not in json_ld_types:
                    json_ld_types.append(t_name)
            for key in ("name", "telephone", "email", "priceRange", "servesCuisine", "hasMenu"):
                if obj.get(key) and key not in schema_summary:
                    schema_summary[key] = obj.get(key)
            if isinstance(obj.get("address"), dict) and "address" not in schema_summary:
                addr = obj["address"]
                parts = [
                    str(addr.get(k, "")).strip()
                    for k in ("streetAddress", "addressLocality", "addressRegion", "addressCountry")
                    if addr.get(k)
                ]
                if parts:
                    schema_summary["address"] = ", ".join(parts)
            if isinstance(obj.get("aggregateRating"), dict) and "rating" not in schema_summary:
                ar = obj["aggregateRating"]
                if ar.get("ratingValue"):
                    schema_summary["rating"] = {
                        "value": ar.get("ratingValue"),
                        "count": ar.get("reviewCount") or ar.get("ratingCount"),
                    }

    # 2. Links, Emails, Phones, WhatsApp, Telegram, Socials, Internal Contact Links
    emails: set[str] = set()
    phones: set[str] = set()
    whatsapp_links: set[str] = set()
    telegram_links: set[str] = set()
    socials: dict[str, list[str]] = {}
    internal_contact_urls: list[str] = []
    has_llms_txt_link = False

    base_host = (urlparse(base_url).hostname or "").lower().removeprefix("www.")

    if schema_summary.get("email") and isinstance(schema_summary["email"], str):
        ce = _clean_email(schema_summary["email"])
        if ce:
            emails.add(ce)
    if schema_summary.get("telephone") and isinstance(schema_summary["telephone"], str):
        cp = _clean_phone(schema_summary["telephone"])
        if cp:
            phones.add(cp)

    for a_tag in soup.find_all("a", href=True):
        href = str(a_tag["href"]).strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        low_href = href.lower()

        if low_href.startswith("mailto:"):
            addr_part = href[7:].split("?")[0]
            ce = _clean_email(addr_part)
            if ce:
                emails.add(ce)
            continue

        if low_href.startswith("tel:"):
            cp = _clean_phone(href[4:].split("?")[0])
            if cp:
                phones.add(cp)
            continue

        full_url = urljoin(base_url, href)
        low_full = full_url.lower()

        if "llms.txt" in low_full:
            has_llms_txt_link = True

        if any(w in low_full for w in ("wa.me/", "api.whatsapp.com/", "whatsapp.com/send", "whatsapp://send")):
            whatsapp_links.add(full_url)
            continue

        if ("t.me/" in low_full or "telegram.me/" in low_full) and "/share/" not in low_full:
            telegram_links.add(full_url)
            continue

        for plat, patterns in SOCIAL_PLATFORMS.items():
            if any(pat in low_full for pat in patterns) and "/sharer" not in low_full and "/intent/" not in low_full:
                socials.setdefault(plat, [])
                if full_url not in socials[plat] and len(socials[plat]) < 3:
                    socials[plat].append(full_url)

        parsed_link = urlparse(full_url)
        link_host = (parsed_link.hostname or "").lower().removeprefix("www.")
        if link_host == base_host and parsed_link.scheme in {"http", "https"}:
            path_and_text = (parsed_link.path + " " + a_tag.get_text(" ", strip=True)).lower()
            if any(hint in path_and_text for hint in CONTACT_PATH_HINTS):
                clean_internal = parsed_link._replace(fragment="").geturl()
                if clean_internal != base_url and clean_internal not in internal_contact_urls:
                    internal_contact_urls.append(clean_internal)

    # 3. Tech stack signatures on raw HTML
    low_html = (html_text or "").lower()
    detected_stack: list[str] = []
    for tech_name, markers in TECH_SIGNATURES:
        if any(m.lower() in low_html for m in markers):
            detected_stack.append(tech_name)
    if whatsapp_links and "WhatsApp Widget" not in detected_stack:
        detected_stack.append("WhatsApp Widget")

    # 4. Clean visible text & emails in visible copy
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()

    for match in EMAIL_RE.findall(soup.get_text(" ", strip=True)):
        ce = _clean_email(match)
        if ce:
            emails.add(ce)

    # Build clean structured Markdown digest
    md_lines: list[str] = []
    business_name = (
        str(schema_summary.get("name") or "").strip()
        or og_site_name
        or (title.split("|")[0].split("—")[0].split("-")[0].strip() if title else base_host)
    )
    if title:
        md_lines.append(f"# {title}")
    if meta_desc:
        md_lines.append(f"> {meta_desc}")

    seen_lines: set[str] = set()
    for elem in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = re.sub(r"\s+", " ", elem.get_text(" ", strip=True)).strip()
        if len(txt) < 18 or txt in seen_lines:
            continue
        seen_lines.add(txt)
        if elem.name in {"h1", "h2", "h3"}:
            md_lines.append(f"\n## {txt}")
        elif elem.name == "li":
            md_lines.append(f"- {txt}")
        else:
            md_lines.append(txt)
        if sum(len(x) for x in md_lines) >= max_markdown_chars:
            break

    markdown_digest = "\n".join(md_lines)[:max_markdown_chars].strip()

    return {
        "business_name": business_name,
        "title": title,
        "meta_description": meta_desc,
        "language": lang,
        "has_mobile_viewport": has_viewport,
        "has_llms_txt": has_llms_txt_link,
        "json_ld_types": json_ld_types,
        "schema_org": schema_summary,
        "emails": sorted(emails),
        "phones": sorted(phones),
        "whatsapp_links": sorted(whatsapp_links),
        "telegram_links": sorted(telegram_links),
        "social_links": socials,
        "detected_stack": sorted(detected_stack),
        "internal_contact_urls": internal_contact_urls,
        "markdown_digest": markdown_digest,
    }


def compute_ai_opportunity(signals: dict[str, Any]) -> dict[str, Any]:
    """Compute a deterministic 0-100 AI & Automation Opportunity Score + concrete sales hooks."""
    score = 0
    gaps: list[str] = []
    pitch_hooks: list[str] = []

    stack = set(signals.get("detected_stack") or [])
    has_whatsapp = bool(signals.get("whatsapp_links")) or ("WhatsApp Widget" in stack)
    has_live_chat = bool(
        stack.intersection({"Intercom", "Crisp Chat", "Tidio Chat", "Zendesk", "Drift", "ManyChat", "Kommo CRM"})
    )
    has_booking = bool(stack.intersection({"Calendly", "Cal.com", "OpenTable"}))
    has_ads_or_analytics = bool(stack.intersection({"Meta Pixel", "Google Tag Manager"}))
    has_delivery_apps = bool(stack.intersection({"Uber Eats", "Rappi", "DiDi Food", "DoorDash"}))
    ld_types = {t.lower() for t in (signals.get("json_ld_types") or [])}
    is_hospitality = has_delivery_apps or bool(
        ld_types.intersection({"restaurant", "foodestablishment", "cafeorcoffeeshop", "bakery", "barorpub"})
    )

    if not has_whatsapp and not has_live_chat:
        score += 30
        gaps.append("No instant messaging or 24/7 AI chat channel (WhatsApp / Web Chat)")
        pitch_hooks.append(
            "Deploy a deterministic 24/7 WhatsApp/Telegram FAQ & Lead Qualification Agent connected to live catalog/SOPs."
        )
    elif has_whatsapp and not has_live_chat:
        score += 10
        gaps.append("Direct WhatsApp link present without automated triage/CRM widget")
        pitch_hooks.append(
            "Upgrade raw WhatsApp link to a zero-hallucination FastAPI/n8n AI responder + automatic CRM lead logging."
        )

    if has_ads_or_analytics and not (has_whatsapp or has_live_chat):
        score += 20
        gaps.append("Paid traffic / analytics tracking active without instant AI conversion capture")
        pitch_hooks.append(
            "Stop ad-spend leakage by capturing visitors instantly via automated WhatsApp/Web AI concierge."
        )

    if not has_booking and (signals.get("phones") or signals.get("emails")):
        score += 15
        gaps.append("Manual phone/email contact without automated appointment or approval workflow")
        pitch_hooks.append(
            "Automate booking, shift/appointment confirmation, and reminders via n8n + WhatsApp API."
        )

    if is_hospitality:
        score += 15
        gaps.append("Hospitality / POS operation eligible for automated billing, shift & direct-order assistant")
        pitch_hooks.append(
            "Connect read-only POS catalog + automated WhatsApp billing & internal team SOP/shift assistant."
        )

    if not ld_types or "faqpage" not in ld_types:
        score += 10
        gaps.append("Missing structured Schema.org / FAQPage JSON-LD for AI Search (GEO)")
        pitch_hooks.append(
            "Add structured Schema.org JSON-LD and `llms.txt` so AI assistants cite accurate prices, hours, and FAQs."
        )

    if not signals.get("has_llms_txt"):
        score += 10
        gaps.append("No `/llms.txt` AI-agent manifest detected")

    score = min(100, score)
    priority_tier = "HIGH" if score >= 55 else ("MEDIUM" if score >= 30 else "LOW")

    return {
        "ai_opportunity_score": score,
        "opportunity_tier": priority_tier,
        "automation_gaps": gaps,
        "pitch_hooks": pitch_hooks,
    }


async def analyze_business_site(
    raw_url: str,
    *,
    crawl_contact_pages: bool = True,
    max_contact_pages: int = 2,
    timeout_secs: int = 15,
    max_markdown_chars: int = 2500,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch and audit a public business URL (and optional internal contact/menu subpages)."""
    try:
        target_url = validate_public_url(raw_url)
    except ValueError as exc:
        return {
            "ok": False,
            "url": raw_url,
            "error": str(exc),
            "chargeable": False,
        }

    owns_client = client is None
    http_client = client or httpx.AsyncClient(
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(timeout_secs),
    )

    try:
        resp = await http_client.get(target_url)
        if resp.status_code >= 400:
            return {
                "ok": False,
                "url": target_url,
                "http_status": resp.status_code,
                "error": f"HTTP {resp.status_code} returned by target site",
                "chargeable": False,
            }

        final_url = str(resp.url)
        # Re-validate final URL after redirects against SSRF
        validate_public_url(final_url)

        signals = parse_html_signals(resp.text, final_url, max_markdown_chars=max_markdown_chars)
        crawled_pages = [final_url]

        # Check /llms.txt existence lightly if not already linked
        parsed_final = urlparse(final_url)
        llms_url = f"{parsed_final.scheme}://{parsed_final.netloc}/llms.txt"
        try:
            llms_resp = await http_client.head(llms_url, timeout=4.0)
            if llms_resp.status_code == 200 and "text" in llms_resp.headers.get("content-type", ""):
                signals["has_llms_txt"] = True
        except Exception:
            pass

        # Optionally crawl up to N internal contact/about/menu pages to enrich contacts & stack
        if crawl_contact_pages and max_contact_pages > 0:
            for sub_url in signals["internal_contact_urls"][:max_contact_pages]:
                try:
                    validate_public_url(sub_url)
                    sub_resp = await http_client.get(sub_url)
                    if sub_resp.status_code >= 400:
                        continue
                    crawled_pages.append(str(sub_resp.url))
                    sub_sig = parse_html_signals(sub_resp.text, str(sub_resp.url), max_markdown_chars=800)
                    signals["emails"] = sorted(set(signals["emails"]) | set(sub_sig["emails"]))
                    signals["phones"] = sorted(set(signals["phones"]) | set(sub_sig["phones"]))
                    signals["whatsapp_links"] = sorted(
                        set(signals["whatsapp_links"]) | set(sub_sig["whatsapp_links"])
                    )
                    signals["telegram_links"] = sorted(
                        set(signals["telegram_links"]) | set(sub_sig["telegram_links"])
                    )
                    signals["detected_stack"] = sorted(
                        set(signals["detected_stack"]) | set(sub_sig["detected_stack"])
                    )
                    signals["json_ld_types"] = sorted(
                        set(signals["json_ld_types"]) | set(sub_sig["json_ld_types"])
                    )
                    for plat, urls in sub_sig["social_links"].items():
                        existing = signals["social_links"].setdefault(plat, [])
                        for u in urls:
                            if u not in existing and len(existing) < 3:
                                existing.append(u)
                except Exception:
                    continue

        opportunity = compute_ai_opportunity(signals)
        has_meaningful_data = bool(
            signals["title"] or signals["markdown_digest"] or signals["emails"] or signals["phones"]
        )

        return {
            "ok": has_meaningful_data,
            "chargeable": has_meaningful_data,
            "url": final_url,
            "http_status": resp.status_code,
            "business_name": signals["business_name"],
            "title": signals["title"],
            "meta_description": signals["meta_description"],
            "language": signals["language"],
            "has_mobile_viewport": signals["has_mobile_viewport"],
            "has_llms_txt": signals["has_llms_txt"],
            "ai_opportunity_score": opportunity["ai_opportunity_score"],
            "opportunity_tier": opportunity["opportunity_tier"],
            "automation_gaps": opportunity["automation_gaps"],
            "pitch_hooks": opportunity["pitch_hooks"],
            "whatsapp_links": signals["whatsapp_links"],
            "telegram_links": signals["telegram_links"],
            "emails": signals["emails"],
            "phones": signals["phones"],
            "social_links": signals["social_links"],
            "detected_stack": signals["detected_stack"],
            "json_ld_types": signals["json_ld_types"],
            "schema_org": signals["schema_org"],
            "crawled_pages": crawled_pages,
            "markdown_digest": signals["markdown_digest"],
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": target_url,
            "error": f"{type(exc).__name__}: {exc}",
            "chargeable": False,
        }
    finally:
        if owns_client:
            await http_client.aclose()
