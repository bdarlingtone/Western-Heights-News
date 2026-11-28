# Operations runbook

## Daily checks (2 minutes)

1. **Overview** — deliveries today, failures in the last 7 days, unhealthy feeds.
2. **Deliveries** — filter `status=failed` and `status=unconfigured`.
3. **Execution log** — any red `failed` job with a non-empty detail.
4. **Latest briefing** — open it and confirm content quality.

## Weekly checks

* Sources → any feed `degraded` or `down` for more than a day.
* Briefings → story counts trending to zero (feeds may be blocked or slow).
* Settings → environment status unchanged (no accidental credential removal).
* Backups present and recent; test a restore quarterly.

---

## Common situations

### "Deliveries record `unconfigured`"

The provider credentials are missing or incomplete. The exact variables are
printed in Settings → Delivery channels and in each delivery record. Fix them,
restart, then use the test buttons.

### "Email recorded `failed` with SMTP authentication failed"

* Gmail: you used the account password. Generate an **App Password** and set
  `SMTP_PASSWORD` to it; 2-Step Verification must be enabled.
* Some hosts block outbound port 587. Try 465 with `SMTP_USE_SSL=true`.
* Confirm `EMAIL_FROM_ADDRESS` is verified with your provider.

### "WhatsApp code 190 — access token invalid or expired"

Temporary tokens last 24 hours. Create a **system user token** (§5.2 of
DEPLOYMENT.md), update `WHATSAPP_ACCESS_TOKEN`, restart.

### "WhatsApp code 131047 — outside 24-hour window"

Expected behaviour when nobody has messaged the business number recently.
Options:

1. Approve and configure a utility template (`WHATSAPP_TEMPLATE_NAME`) — the
   agent uses it automatically.
2. Message the business number from the recipient phone to reopen the window.

### "WhatsApp code 131026 — recipient not on WhatsApp / not opted in"

Confirm the number is correct, that the recipient has accepted the opt-in
prompt, and that the number is in international format without `+`
(`265994455265`).

### "No stories in the briefing"

* Overview → Collect, then check the execution log for how many sources were
  reachable.
* If the host has no outbound internet access to news sites, every feed fails.
  Whitelist outbound HTTPS to the feed domains, or run the producer on a host
  with access.
* A high `min_score` (Settings) can filter everything; 35 is balanced.
* After a long pause, the look-back window may have no eligible stories — the
  briefing will say so rather than invent filler.

### "The dashboard says automation is paused"

Overview → **Resume automation**, or `POST /api/v1/preferences` with
`{"automation_paused": false}` as an editor. Paused slots are recorded as
`skipped` and are not replayed automatically.

### A scheduled slot did not run

* Check `settings.enable_scheduler` and the scheduler status on Overview.
* The catch-up window is 90 minutes; if the host was down longer, run
  Overview → **Send briefing** once.
* With multiple workers the in-process scheduler is disabled by design — use
  the webhook trigger.

### "Rate limited" when clicking quickly

Expected. Login allows 10 attempts per 5 minutes per IP; manual collection 6
per 5 minutes; delivery 4 per 10 minutes. Wait for the indicated retry time.

---

## Interpreting delivery statuses

| Status | Meaning | Action |
|---|---|---|
| `sent` | Provider accepted with an id | none |
| `failed` | Provider rejected or network error | read `error`, fix, retry from the briefing page |
| `unconfigured` | Credentials absent | configure provider, restart |
| `skipped` | Channel disabled, automation paused, or WhatsApp opt-in missing | intentional — verify it is expected |
| `sending` | In flight | if stale after 10 minutes, check the execution log |

**Never assume a message arrived because the UI shows a briefing.** Open
**Deliveries** and confirm `sent` with a provider message id.

---

## Regenerating content safely

* **Re-collect**: Overview → Collect (idempotent; duplicates are filtered).
* **Re-deliver a briefing**: open the briefing → *Retry email / Retry
  WhatsApp*. Each attempt is a new delivery record.
* **Force a slot**: send a manual briefing. Slots themselves are
  single-attempt to prevent double sends.
* **Remove demo data**: `python -m scripts.seed_demo --wipe`.

---

## Adding sources

Sources → Add or edit. Use the **Test feed** button first. Choose:

* **Category** — the source's primary beat (used as a classification hint).
* **Region** — `Africa` gives the African relevance boost.
* **Credibility** — 90+ for primary sources (regulators, vendors, wire
  services), 80–89 for established outlets, 70–79 for smaller outlets.

Feeds that return 404/410 should be disabled; the agent retries automatically
but repeatedly failing feeds are hidden behind the `down` health state.

### Malawian and regional monitoring targets

Many national outlets lack stable RSS. Verify a feed URL with the Test button
before adding. Suggested starting points to check: MACRA (`macra.org.mw`),
Nyasa Times, The Nation (Malawi), Times of Zambia, The Herald (Zimbabwe),
Daily News Tanzania, Jornal Notícias (Mozambique). Where no feed exists, use
the outlet's site search manually and add any confirmed feed later.

---

## Security incidents

1. **Suspected credential leak** — rotate `SECRET_KEY` (invalidates all
   sessions), `ADMIN_PASSWORD`, SMTP password, WhatsApp token and AI key.
   Revoke automation tokens in Settings.
2. **Suspicious account** — Settings → Team access → **Revoke** sessions,
   then deactivate the account.
3. **Review** the audit trail (Execution log → Audit trail) for actor, action
   and IP.
4. **Article-borne prompt injection** — expected and handled: content is
   fenced as untrusted data. Injection attempts are visible in the
   verification risks and never alter instructions.

---

## Health monitoring

| Endpoint | Purpose | Auth |
|---|---|---|
| `/healthz` | liveness (DB ping) | none |
| `/api/health` | DB, scheduler jobs, providers, startup warnings | none |
| `/api/v1/summary` | metrics for the dashboard | session |

Recommended alert rules:

* `/healthz` non-200 for 3 minutes → page.
* any delivery `failed` → dashboard check; two consecutive failures on the
  same channel → email alert is sent automatically by the agent.
* scheduler `last_error` non-empty → investigate.

---

## Retention and data hygiene

* `RETENTION_DAYS` (default 180) prunes unused articles, job runs, slots and
  deliveries nightly at 02:15 CAT.
* Briefings used for audit are retained until the same cutoff.
* Exported CSVs mask recipient addresses.
* Recipient lists are visible only to signed-in users.

---

## Release checklist

```bash
.venv/bin/python -m pytest tests -q                 # 65 tests
.venv/bin/python -m compileall -q app scripts        # syntax/import sanity
.venv/bin/python scripts/backup_db.py --verify       # backup before deploy
.venv/bin/python scripts/verify_delivery.py          # after deploy
```
