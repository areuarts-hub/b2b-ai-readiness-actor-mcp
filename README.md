# B2B Lead & AI-Readiness Website Intelligence (Apify PPE Actor + MCP Server)

Deterministic B2B website intelligence and AI-automation gap auditor designed for **AI Agents (via Apify MCP Server or local stdio MCP)**, **n8n lead-enrichment pipelines**, and **AI automation agencies**.

Unlike raw HTML scrapers that flood LLM context windows with 100k tokens of DOM noise, this Actor extracts **clean, structured business intelligence + a 0–100 AI Automation Opportunity Score** in seconds.

![B2B Lead & AI-Readiness Website Intelligence Demo](assets/demo-readme-loop.gif)

*Live on [Apify Store (`areuarts/b2b-ai-readiness-actor-mcp`)](https://apify.com/areuarts/b2b-ai-readiness-actor-mcp) — Fair Pay-Per-Event (`$0.02` per valid analyzed lead, `$0.00` on failed or SSRF-blocked URLs).*

## What It Extracts per Business Website

1. **Verified Contact & Instant Messaging Channels**
   - Direct **WhatsApp** (`wa.me`, `api.whatsapp.com`) and **Telegram** links
   - De-noised **business emails** (filters out false-positive asset filenames like `logo@2x.png` or `sentry.io`)
   - Normalized **phone numbers** (`tel:` links and `Schema.org` telephone metadata)
   - Official social profiles (`Instagram`, `Facebook`, `TikTok`, `LinkedIn`, `X/Twitter`, `YouTube`)
   - Smart internal discovery of `/contact`, `/contacto`, `/about`, `/menu`, and `/pricing` pages on the same domain
2. **Tech, POS, CRM & Chat Widget Stack (`detected_stack`)**
   - Chat & CRM: `WhatsApp Widget`, `Intercom`, `Crisp Chat`, `Tidio Chat`, `Zendesk`, `Drift`, `HubSpot`, `Kommo CRM`, `ManyChat`
   - Booking, E-Commerce & POS/Delivery: `Shopify`, `WooCommerce`, `Stripe`, `MercadoPago`, `Calendly`, `Cal.com`, `Uber Eats`, `Rappi`, `DiDi Food`, `DoorDash`, `Toast POS`, `Square`, `Fudo POS`, `OpenTable`
   - Marketing Pixels: `Google Tag Manager`, `Meta Pixel`
3. **Structured `Schema.org` / JSON-LD & GEO (`llms.txt`) Signals**
   - Extracts `LocalBusiness`, `Restaurant`, `Organization`, `FAQPage`, ratings, address, and `/llms.txt` availability.
4. **AI Automation Opportunity Score (0–100) + Actionable Sales Hooks**
   - Automatically identifies high-ROI automation gaps (e.g., paid ad pixels running without 24/7 WhatsApp/Web chat capture, manual email/phone booking without scheduling workflows, hospitality sites on third-party delivery apps without direct automated ordering) and generates concrete pitch angles.
5. **Token-Budgeted Clean Markdown Digest**
   - Clean, deduplicated Markdown summary ready to pass straight into Claude, GPT, or n8n AI Agent nodes.

## Fair Pay-Per-Event (PPE) Billing Guarantee

- Charges the `lead-analyzed` event **only when a valid public webpage is successfully fetched and parsed**.
- Unreachable domains, HTTP `4xx/5xx` responses, timeouts, or blocked private URLs **never trigger a charge**.

## 3 Ways to Run

### 1. On Apify Store / via `apify-mcp-server`
Pass `{ "urls": ["https://your-prospect.com"], "crawlContactPages": true }`. Works seamlessly when invoked dynamically by AI agents through `apify-mcp-server`.

### 2. As a Local MCP Server (Claude Code / Cursor / Antigravity)
```bash
claude mcp add b2b-ai-readiness -- uv --directory "/path/to/b2b-ai-readiness-actor-mcp" run python -m src.mcp_server
```
Exposes `analyze_business_website` and `batch_rank_b2b_leads`.

### 3. As a Local CLI
```bash
uv run python -m src.cli https://apify.com --format markdown
```
