# Architecture

## 1. Overview

```
                        ┌────────────────────────────────────────────┐
                        │            FastAPI application             │
                        │                                            │
  RSS/Atom feeds ──────▶│  collector ──▶ dedupe ──▶ scoring ──▶ DB   │
  (44 sources)          │      │            │                        │
                        │      ▼            ▼                        │
  Original articles ───▶│  extract ───▶ verification record          │
                        │      │                                     │
                        │      ▼                                     │
                        │  AI client (optional) / deterministic      │
                        │      │                                     │
  APScheduler ─────────▶│  composer ──▶ notify (SMTP / SendGrid /    │
  (Africa/Blantyre)     │      │          WhatsApp Cloud API)        │
                        │      ▼                                     │
                        │  briefings · deliveries · job_runs · audit │
                        └────────────────────────────────────────────┘
                                     │
                          SQLite (default) / PostgreSQL
```

The application is deliberately a **single deployable process with a
persistent database**. APScheduler runs inside the web process for a single
instance; a token-authenticated webhook covers multi-instance or
platform-scheduled deployments.

## 2. Data model

| Table | Purpose | Key constraints |
|---|---|---|
| `users` | Administrators, editors, viewers | unique email, role, lockout counters |
| `sessions` | Server-side session registry | token **digest** only, revocation flag |
| `sources` | Monitored feeds | unique feed URL, credibility, health counters |
| `categories` | Taxonomy + keyword lists | unique slug |
| `articles` | Collected stories | **unique `url_hash`**, canonical URL, fingerprint, score breakdown, verification record |
| `briefings` | Composed editions | unique reference, rendered HTML/text/WhatsApp bodies |
| `deliveries` | Per-channel send attempts | status, provider message id, raw response |
| `delivery_slots` | Scheduled executions | **unique `slot_key`** → exactly-once |
| `job_runs` | Agent execution log | job, trigger, status, stats, duration |
| `app_settings` | Preferences (JSON) | single row keyed `preferences` |
| `recipients` | Additional recipients | channel + address |
| `audit_logs` | Privileged actions | actor, action, IP, timestamp |
| `webhook_tokens` | External scheduler tokens | revocable |

All datetimes are stored UTC through a custom `UTCDateTime` type that
round-trips timezone-aware values on SQLite as well as PostgreSQL. Local
rendering always converts to `Africa/Blantyre`.

### Article lifecycle

```
pending ──enrich──▶ done            (editorial + verification populated)
   │
   └──failure──▶ failed ──retry window──▶ pending
```

`used_count` / `last_used_at` prevent re-sending the same story. Duplicates
found during collection are counted but not inserted; the unique URL hash makes
re-insertion impossible even under concurrency.

## 3. Ranking engine (`app/services/scoring.py`)

Scores are deterministic and fully explainable. Components:

| Component | Max | Source |
|---|---|---|
| Credibility | 22 | source rating (0–100) × 0.22 |
| Significance | 18 | urgent-security language, major-company mentions, material figures |
| Recency | 20 | age of publication (≤1h = 20, ≤24h = 11, >96h = 0) |
| African relevance | 14 | African newsroom (+8) and country/operator terms |
| Security implications | 9 | vulnerability/breach vocabulary |
| Category relevance | ~10 | taxonomy weight |
| **Penalties** | −∞…0 | low-signal content, opinion framing, missing date, thin summary, unconfirmed language |

```
score = credibility + significance + recency + africa + security + relevance − penalties
```

Priority thresholds:

* **CRITICAL** — score ≥ 82, or ≥ 62 with actively-exploited security language
* **HIGH** — score ≥ 66
* **MEDIUM** — score ≥ 46
* **LOW** — everything else

Each article stores `score_breakdown` including named reasons, so the
dashboard can justify every ranking decision.

### Story selection for a briefing

1. Filter: not duplicate, score ≥ `min_score`, published/fetched inside the
   look-back window, not used in the recent-reuse window, allowed category and
   region.
2. Apply an African boost when enabled; apply decay for older items.
3. Sort by priority then decayed score.
4. Cap at three stories per category and `max_stories` overall.
5. Order sections in editorial sequence (AI → security → networking → … → Africa).

## 4. Verification (`app/services/extract.py`)

For every enriched article the agent records:

* whether the original page was retrieved (HTTP 200, HTML);
* the publication date from the feed, page metadata or JSON-LD;
* whether structured article markup and a byline are present;
* independent corroboration (other domains with fuzzy title similarity ≥ 72);
* risks: future-dated publication, story older than 72 hours, missing date,
  opinion framing, unconfirmed/attributed language, no corroboration for
  high-priority items.

Status values: `confirmed`, `single_source`, `needs_review`, `unverified`,
`demo` (demo dataset only). `needs_review` items are demoted by 8 points during
selection and visibly flagged in the email and WhatsApp output.

## 5. Prompt-injection defence

Retrieved text is untrusted data, never instructions:

1. Every system prompt states that the article is untrusted and that
   instructions inside it must be ignored.
2. Article bodies are fenced with explicit `<<<BEGIN UNTRUSTED …>>>` delimiters;
   any embedded `<<<` / `>>>` sequences are neutralised to prevent breakout.
3. The AI is asked for JSON only; responses are parsed defensively and rejected
   if the summary is implausibly short.
4. `detect_instructions()` flags classic injection patterns for logging/tests.
5. A deterministic writer produces the briefing when the model is unavailable
   or returns unusable output, so a malicious article cannot halt delivery.

## 6. Scheduling

* Timezone: `Africa/Blantyre` (CAT, UTC+2, **no DST** — verified in tests).
* Two preset modes: five slots (06:30, 09:30, 12:30, 15:30, 19:30) or three
  (07:00, 13:00, 19:00). Times are editable.
* A one-minute heartbeat evaluates which slot is due, so slot edits apply
  immediately without rebuilding cron jobs.
* Catch-up: if the process was offline, the **most recent** missed slot within
  a 90-minute grace window runs once. Older missed slots are not replayed in a
  burst — the recipient gets the freshest edition.
* Exactly-once: `delivery_slots.slot_key` is unique and a slot is attempted at
  most once unless an operator forces a re-run.
* Periodic collection runs on its own interval (default 60 minutes), so the
  corpus stays warm between briefings.
* Nightly retention cleanup at 02:15 CAT.

### Source coverage

`app/sources_seed.py` is the curated source registry: 57 hand-picked feeds plus
32 additional vetted endpoints (89 total, all unique). African coverage is
explicit rather than incidental — every country named in the brief has at
least one dedicated national feed (Malawi ×2, Zambia ×2, Zimbabwe ×2,
Tanzania ×2, Mozambique ×1, South Africa ×2, Kenya ×2), recorded in the
`country` column of `sources`. The dashboard aggregates those rows into an
"African desk coverage" panel showing stories collected per country and how
many of that country's feeds are currently healthy. Seeding is additive: new
feeds are inserted on boot, and existing rows only receive metadata
(`country`) that they are missing, so operator edits are never overwritten.

### Daily digest

The final slot of each local day is composed with a **"Today at a glance"**
block: every edition delivered that day, its time, story count and lead
headlines, appended above the evening stories in both the email and the
WhatsApp message. This guarantees a complete daily record even if the recipient
skims earlier briefings.

### Deployment patterns

| Pattern | Configuration |
|---|---|
| Single instance (recommended) | `ENABLE_SCHEDULER=true`, one process |
| Platform cron / serverless | `ENABLE_SCHEDULER=false`; call `POST /api/v1/trigger/slot` every minute with a bearer token |
| Multiple web workers | Scheduler disabled automatically by the entrypoint; use the webhook |

## 7. Delivery honesty

A delivery is `sent` **only** when:

* SMTP: the server accepts the message (2xx, no refused recipients), or
* SendGrid: HTTP 2xx with an accepted message, or
* WhatsApp: HTTP 200 with a `wamid…` message id from Graph.

Other outcomes:

| Status | Meaning |
|---|---|
| `failed` | provider rejected or network error (retried when transient) |
| `unconfigured` | credentials absent — with the exact missing variables |
| `skipped` | channel disabled, automation paused, or WhatsApp opt-in not confirmed |

When every configured channel fails, the administrator receives an alert email
with the failing detail. Nothing is ever reported as delivered without a
provider acknowledgement.

## 8. Security model

| Control | Implementation |
|---|---|
| Passwords | scrypt (n=2¹⁴, r=8, p=1), per-password salt, 10-char policy |
| Sessions | 128-bit id + 256-bit secret; only SHA-256 digests stored; HttpOnly, SameSite=Lax, Secure in production; server-side revocation |
| CSRF | HMAC token bound to the session, required on every state-changing form |
| RBAC | `admin` (users, tokens), `editor` (content, delivery), `viewer` (read-only) |
| Throttling | per-IP sliding windows on login, collection, delivery, provider tests |
| Lockout | 5 failed logins → 15-minute account lock |
| Headers | CSP, X-Frame-Options DENY, nosniff, Referrer-Policy, HSTS when HTTPS |
| Input validation | Pydantic settings, typed preference validation, URL scheme checks, HTML escaping in templates |
| Secrets | environment only; `.env` ignored by git; no secrets in logs (recipients masked in CSV exports) |
| Audit | every privileged action recorded with actor and IP |
| Webhooks | bearer tokens stored as digests, revocable, last-used tracked |

Public surface: `/login`, `/healthz`, `/api/health`, `/robots.txt` and the
tokenised briefing preview. Everything else requires a session.

## 9. Reliability

* Per-feed isolation: one failing source cannot abort a collection run.
* Bounded concurrency (8 feeds, 3 enrichment workers) to avoid overload.
* Retry with exponential backoff for transient delivery errors; permanent
  errors surface immediately with actionable text.
* `pool_pre_ping` and recycling for PostgreSQL; WAL mode and busy timeout for
  SQLite.
* Job-level error capture with automatic administrator notification.
* Idempotent bootstrap: restarting the process never duplicates seeds.
* Database backups via `scripts/backup_db.py` (SQLite backup API / `pg_dump`),
  verified with `PRAGMA integrity_check`.

## 10. Scaling path

The current design favours simplicity and reliability for one administrator.
To scale:

1. Move SQLite → managed PostgreSQL (`DATABASE_URL` only).
2. Disable the in-process scheduler; run collection and delivery as separate
   workers triggered by the webhook or a queue.
3. Add a Celery/Redis queue between collection and enrichment for very large
   source lists.
4. Multiple web replicas are safe because delivery idempotency lives in the
   database, not in process memory.
