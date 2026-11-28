# Western Heights News — Technology & ICT Intelligence Agent

An autonomous newsroom for technology and ICT news. It continuously discovers,
verifies, ranks, summarises and delivers briefings to **email** and **WhatsApp**
on a schedule tuned for **Africa/Blantyre (CAT)** — with a full operations
dashboard, explainable ranking, duplicate suppression and honest delivery
reporting.

> **Status:** complete application. Collection, verification, ranking,
> summarisation, scheduling, email delivery, WhatsApp Cloud API delivery,
> the dashboard, authentication and the test suite are implemented.
> Live email/WhatsApp delivery requires your provider credentials — see
> [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). The agent never reports a
> delivery as successful without a provider acknowledgement.

---

## What it does

```
DISCOVER → COLLECT → VERIFY → ANALYSE → CLASSIFY → RANK → SUMMARISE →
FORMAT → DISTRIBUTE → LOG
```

| Stage | Implementation |
|---|---|
| **Discover / collect** | 44 curated RSS/Atom feeds (global, AI, security, developer, cloud, networking, African), concurrent polling with per-feed health tracking |
| **Verify** | Original-page retrieval, publication-date recovery (meta + JSON-LD), independent corroboration search, opinion/rumour flagging, transparent verification record per article |
| **Analyse / classify** | Keyword-weighted taxonomy across 9 categories with confidence scoring |
| **Rank** | Explainable 0–100 score: credibility, recency, significance, African relevance, security impact, penalties → `CRITICAL / HIGH / MEDIUM / LOW` |
| **Summarise** | AI (OpenAI / Anthropic / Gemini / any OpenAI-compatible endpoint) **or** a deterministic extractive writer — never fabricated facts |
| **Format** | Responsive HTML email (Outlook/Gmail/mobile tested markup), plain-text alternative, WhatsApp-optimised message with pagination |
| **Distribute** | SMTP or SendGrid; official WhatsApp Cloud API with approved-template fallback; exponential-backoff retries; administrator failure alerts |
| **Log** | Every run, provider response and administrative action is recorded and visible in the dashboard |

## Highlights

- **Five or three daily briefings** at the times you choose, in CAT, with a
  catch-up window after downtime and exactly-once delivery guarantees. The
  evening edition adds a "today at a glance" digest of every earlier edition.
- **Seven African country desks** — Malawi, Zambia, Zimbabwe, Tanzania,
  Mozambique, South Africa and Kenya each have dedicated national feeds where
  the outlet syndicates one, with per-country coverage tracking on the
  dashboard.
- **Deduplication in three layers** — canonical URL, title fingerprint and
  fuzzy similarity — plus a "recently used" window so no story is sent twice.
- **Never invents news.** If nothing clears the quality threshold, the
  briefing says so. Provider failures are recorded as `failed`, missing
  credentials as `unconfigured` — never as `sent`.
- **African focus** — regional sources and an explicit ranking boost, plus a
  dedicated daily African technology edition.
- **Prompt-injection defence** — fetched article text is fenced as untrusted
  data with explicit system-prompt constraints; instructions inside articles
  are ignored.
- **Secure by default** — scrypt password hashing, server-side sessions with
  revocation, CSRF on every state change, role-based access (admin / editor /
  viewer), login throttling and lockout, CSP and security headers, audit log.
- **85 automated tests** covering scoring, dedupe, extraction, scheduling,
  auth/CSRF/RBAC, real SMTP acceptance, mocked WhatsApp Graph API, pipeline
  idempotency, restart recovery, CSV exports, preview tokens, automation-token
  revocation, rate limiting, backups and a full end-to-end pipeline.

---

## Start command

Any host — Render, Railway, Fly.io, a VPS, Docker — starts the service with:

```bash
bash scripts/entrypoint.sh
```

It resolves `uvicorn` from `.venv` or `PATH`, binds to `$PORT`, normalises a
`postgres://` URL for SQLAlchemy, derives `PUBLIC_BASE_URL` from
`RENDER_EXTERNAL_URL`, and handles proxy headers. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the Render service type, plan and
disk settings.

## Quick start (local)

```bash
git clone <your-repo> && cd Western-Heights-News
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

cp .env.example .env          # then edit: SECRET_KEY, ADMIN_PASSWORD, providers
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open <http://localhost:8000> and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
If you do not set `ADMIN_PASSWORD`, a random one is written to
`instance/initial-admin-password.txt` on first start.

Want the dashboard populated for a walkthrough? Load the clearly-labelled demo
dataset (every summary is prefixed `Demo data —`):

```bash
.venv/bin/python -m scripts.seed_demo          # load
.venv/bin/python -m scripts.seed_demo --wipe   # remove before going live
```

## Verify delivery before trusting the schedule

```bash
.venv/bin/python scripts/verify_delivery.py \
  --email bdarlingtone@gmail.com \
  --whatsapp 265994455265
```

This performs a **real** send on each configured channel, prints the provider's
verbatim response and exits non-zero if a configured channel fails.

## Sending a briefing now

Dashboard → **Send briefing**. Or from the CLI:

```bash
.venv/bin/python -m scripts.run_cycle --mode collect_deliver
```

---

## Project layout

```
app/
  main.py              FastAPI app, lifespan, security headers, health checks
  api.py               Dashboard routes + JSON API + external trigger webhook
  config.py            Typed settings from environment variables
  database.py          Engine, session factory, UTC-safe datetime type
  models.py            ORM: users, sources, categories, articles, briefings,
                       deliveries, slots, job runs, audit, sessions, tokens
  security.py          scrypt hashing, sessions, CSRF, rate limiting
  deps.py              FastAPI dependencies (auth, RBAC, CSRF, throttling)
  scheduler.py         APScheduler in Africa/Blantyre with catch-up
  seed.py              First-run bootstrap (admin, sources, categories)
  taxonomy.py          Categories, keyword weights, ranking terms
  sources_seed.py      Curated feed catalogue incl. African outlets
  services/
    collector.py       Concurrent RSS/Atom collection + feed health
    extract.py         Page retrieval, content extraction, verification
    dedupe.py          URL/title/fuzzy duplicate detection + corroboration
    scoring.py         Classification and explainable ranking engine
    ai.py              Provider-agnostic AI client with injection defence
    composer.py        Story selection, editorial layout, email/WhatsApp render
    notify.py          SMTP, SendGrid, WhatsApp Cloud API (honest statuses)
    pipeline.py        Orchestration, job logging, dashboard analytics
    preferences.py     Validated settings, slots, CAT timezone maths
templates/             Jinja2 dashboard + responsive email templates
static/                CSS design system and vanilla JS (CSP-safe)
scripts/               backup_db.py, verify_delivery.py, run_cycle.py,
                       seed_demo.py, entrypoint.sh
tests/                 85 automated tests (incl. full-pipeline end-to-end)
docs/                  ARCHITECTURE.md, DEPLOYMENT.md, OPERATIONS.md
```

## Documentation

| Document | Contents |
|---|---|
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Step-by-step production deployment, Gmail/SendGrid email, WhatsApp Business Cloud API setup, HTTPS, backups, cron fallback |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System design, data model, ranking formula, schedules, security model, reliability guarantees |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) | Daily operations, troubleshooting, provider error codes, runbooks |

## Configuration summary

All configuration is environment-based — no secrets in code. See
[`.env.example`](.env.example) for the full annotated list.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | 64-char random string for sessions and CSRF |
| `DATABASE_URL` | `sqlite:///./instance/whn.db` or PostgreSQL |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | Bootstrap administrator |
| `EMAIL_PROVIDER` + SMTP/SendGrid vars | Email delivery |
| `WHATSAPP_PROVIDER` + Cloud API vars | WhatsApp delivery |
| `WHATSAPP_OPT_IN_CONFIRMED` | Must be `true` before any WhatsApp message is sent |
| `AI_PROVIDER` / `AI_API_KEY` / `AI_MODEL` | Optional AI summaries (deterministic writer otherwise) |

## Testing

```bash
.venv/bin/python -m pytest tests -v
```

The suite never touches the public internet: feeds, SMTP and the WhatsApp Graph
API are all exercised against local protocol-accurate doubles.

## Known limits (by design, stated plainly)

* **Feeds can change.** Outlets occasionally move or retire RSS endpoints. The
  agent records feed health and marks failing sources; re-check them from
  Sources when a feed shows `down`.
* **Some publishers block automated requests.** When the original page cannot
  be fetched, the brief uses the publisher's syndicated summary and marks the
  item `needs_review` rather than fabricating detail.
* **WhatsApp outside the 24-hour window** requires a Meta-approved template;
  without one, Meta rejects the message and the agent records the failure with
  the exact error code.
* **Demo mode is labelled.** `scripts/seed_demo.py` prefixes every summary with
  `Demo data —` and tags briefings `[DEMO DATA]` so no one mistakes the
  walkthrough content for reporting.
* **Single-scheduler design.** One process owns the schedule. Multiple replicas
  should use the token-authenticated trigger endpoint (documented above).

## Licence and attribution

Application code: use freely within your organisation. News content remains the
copyright of the publishers cited in every brief; summaries are original
writing and every item links to its source.
