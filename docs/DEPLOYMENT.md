# Deployment and configuration

This guide takes the repository from a fresh clone to a running, verified
production service delivering to your email and WhatsApp.

---

## 1. Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.11+ | 3.12 recommended (matches the Dockerfile) |
| A host | Render/Railway/Fly.io/a VPS; needs a **persistent disk** for SQLite or a managed PostgreSQL |
| An email provider | Gmail App Password (simplest), Brevo, Mailgun, Zoho, Fastmail, or SendGrid |
| A WhatsApp Business account | Meta Business Suite + WhatsApp Cloud API (official only) |
| Optional AI key | OpenAI, Anthropic, Gemini, or any OpenAI-compatible endpoint |

> **Important:** the free tiers of most PaaS providers sleep or restart
> frequently, which interrupts scheduling. Use a plan that runs continuously,
> or use the external-cron pattern in §9.

---

## 2. Generate secrets

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"     # SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(12) + 'Aa1')"  # ADMIN_PASSWORD
```

Store `SECRET_KEY` in your host's secret manager, never in git.

---

## 3. Deploy

### Option A — Docker (any host)

```bash
docker build -t whn-agent .
docker run -d --name whn-agent \
  -p 8000:8000 \
  -v whn_instance:/app/instance \
  --env-file .env \
  --restart unless-stopped \
  whn-agent
```

The image includes `tzdata` (required for `Africa/Blantyre`), runs as an
unprivileged user, and exposes a container healthcheck on `/healthz`.

### Option B — Render (blueprint included)

1. Push the repository to GitHub.
2. Render → **New → Blueprint** → select the repo. `render.yaml` provisions a
   Docker web service with a 1 GB disk mounted at `/app/instance`.
3. Fill the `sync: false` variables in the Render dashboard:
   `ADMIN_PASSWORD`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `EMAIL_FROM_ADDRESS`,
   `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, optionally `AI_API_KEY`.
4. Deploy. `PUBLIC_BASE_URL` is picked up automatically from
   `RENDER_EXTERNAL_URL`.
5. Wait for the health check to pass, then open the service URL and sign in.

> Choose the **starter** plan (or higher). The free plan spins down and cannot
> keep a scheduler running.

### Option C — Railway / Fly.io / VPS

* Build: `pip install -r requirements.txt`
* Start: `bash scripts/entrypoint.sh` (normalises `postgres://` URLs, respects
  `$PORT`, disables the scheduler when `WEB_CONCURRENCY > 1`)
* Persist `/app/instance` (SQLite + backups) or set `DATABASE_URL` to
  PostgreSQL: `postgresql+psycopg://user:pass@host:5432/whn`
* Point the platform health check at `/healthz`

### PostgreSQL (recommended beyond a single small instance)

```env
DATABASE_URL=postgresql+psycopg://user:password@host:5432/whn
```

Tables are created automatically on first start. Take scheduled backups with
`python scripts/backup_db.py` (uses `pg_dump` when available).

---

## 4. Email delivery

### Option A — Gmail with an App Password (fastest)

1. Google Account → **Security** → enable **2-Step Verification**.
2. **Security → App passwords** → create one named "Western Heights News".
3. Configure:

```env
EMAIL_PROVIDER=smtp
EMAIL_FROM_NAME=Western Heights News
EMAIL_FROM_ADDRESS=bdarlingtone@gmail.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USE_TLS=true
SMTP_USERNAME=bdarlingtone@gmail.com
SMTP_PASSWORD=the-16-character-app-password
```

Gmail limits free accounts to roughly 500 recipients/day — far above the
40–80 briefings/month this service sends.

### Option B — Brevo / Mailgun / Zoho / Fastmail (better deliverability)

Use the provider's SMTP host, port 587 with STARTTLS (or 465 with SSL), the
SMTP username/password, and a verified sender address in `EMAIL_FROM_ADDRESS`.
Verify the sending domain (SPF, DKIM, DMARC) so briefings do not land in spam.

### Option C — SendGrid API

```env
EMAIL_PROVIDER=sendgrid
SENDGRID_API_KEY=SG.xxxxxxxx
EMAIL_FROM_ADDRESS=briefings@yourdomain.com   # must be a verified sender
```

### Verify

```bash
python scripts/verify_delivery.py --email bdarlingtone@gmail.com --skip-whatsapp
```

A real message is sent and the SMTP/SendGrid response is printed. The dashboard
**Settings → Delivery channels → Send test email** does the same thing.

---

## 5. WhatsApp Cloud API (official only)

The application uses **only** Meta's WhatsApp Business Cloud API. Unofficial
automation libraries risk permanent bans and violate Meta policy.

### 5.1 Create the app and number

1. Create a **Meta Business account** at <https://business.facebook.com>.
2. Go to <https://developers.facebook.com> → **My Apps** → **Create app** →
   type **Business**.
3. Add the **WhatsApp** product.
4. The setup screen provides a **test number** (free) and a **Phone Number ID**.
   For production, add your own number under **WhatsApp → API Setup** and
   complete Business Verification.
5. Under **WhatsApp → API Setup**, add your personal number
   (`+265 994 455 265`) to the allowed recipients while testing, and confirm
   the opt-in message WhatsApp sends you.

### 5.2 Get a permanent access token

Temporary tokens expire in 24 hours. Create a system user token:

1. **business.facebook.com → Settings → Users → System users** → add a system
   user (Admin).
2. **Assign assets** → your app (and the WhatsApp account) → **Full control**.
3. **Generate new token** → app → permissions
   `whatsapp_business_messaging`, `whatsapp_business_management` → copy it.
4. This token is long-lived. Rotate it if it is ever exposed.

### 5.3 Configure

```env
WHATSAPP_PROVIDER=cloud_api
WHATSAPP_PHONE_NUMBER_ID=123456789012345
WHATSAPP_ACCESS_TOKEN=EAAG...
WHATSAPP_API_VERSION=v23.0
WHATSAPP_OPT_IN_CONFIRMED=true
WHATSAPP_TEMPLATE_NAME=          # optional, see 5.5
WHATSAPP_TEMPLATE_LANGUAGE=en
```

`WHATSAPP_OPT_IN_CONFIRMED=true` is an explicit operator assertion that the
recipient has opted in to receiving business messages. With it `false`, the
agent will not send WhatsApp messages and records the delivery as `skipped`.

### 5.4 The 24-hour customer service window

Meta only allows free-form text messages within 24 hours of the recipient's
last message to your business number. In practice:

* When you message the business number (or reply to a notification), the
  window opens for 24 hours — scheduled briefings within that window go out as
  normal text.
* Outside the window, the API returns error **131047**. The agent automatically
  retries with your approved template when one is configured.

### 5.5 Approved template for reliable daily delivery

1. **WhatsApp Manager → Message templates → Create template**
   * Category: **Utility**
   * Name: `tech_briefing`
   * Language: English (US) (or your choice)
   * Body, with two variables:

     ```
     Hello {{1}}, your Western Heights technology briefing is ready.

     {{2}}
     ```
2. Submit for review (usually minutes to a few hours).
3. Set `WHATSAPP_TEMPLATE_NAME=tech_briefing` and
   `WHATSAPP_TEMPLATE_LANGUAGE=en_US` (or `en` for plain English).

The agent fills `{{1}}` with the recipient's first name and `{{2}}` with the
briefing header and first stories, then follows with the remaining parts as
text inside the newly opened window.

**Policy notes**

* Recipient opt-in must be genuine. Record how and when consent was given
  (for example a WhatsApp message from the recipient asking for updates).
  `WHATSAPP_OPT_IN_CONFIRMED=true` is your assertion that this is true.
* Utility templates are appropriate for briefings the recipient requested.
  Marketing category templates have different pricing and stricter consent
  rules.
* Keep the opt-out instruction visible in each briefing. If the recipient asks
  to stop, disable their recipient record and the channel in Settings.
* Never use unofficial WhatsApp libraries; they violate Meta policy and risk
  account bans.

### 5.6 Verify

```bash
python scripts/verify_delivery.py --whatsapp 265994455265 --skip-email
```

Expected output includes `status: sent` and a `wamid…` message id. Error codes
are translated into actionable messages (see `docs/OPERATIONS.md`).

---

## 6. AI summaries (optional)

Without an AI key the agent uses a deterministic, extractive writer: briefings
still contain accurate summaries, "why it matters" and implications derived
from the taxonomy. With a key, summaries become more natural and can extract
claims from the full article body.

```env
AI_PROVIDER=openai         # openai | anthropic | gemini | openai_compatible
AI_MODEL=gpt-4.1-mini
AI_API_KEY=sk-...
```

Alternatives:

```env
# Anthropic
AI_PROVIDER=anthropic
AI_MODEL=claude-sonnet-4-5

# Google Gemini
AI_PROVIDER=gemini
AI_MODEL=gemini-2.5-flash

# Any OpenAI-compatible endpoint (Groq, DeepSeek, Together, Ollama, vLLM)
AI_PROVIDER=openai_compatible
AI_BASE_URL=https://api.groq.com/openai/v1
AI_MODEL=llama-3.3-70b-versatile
AI_API_KEY=gsk_...
```

The AI is used only for summarising already-selected stories. Failure or
absence never blocks a briefing.

---

## 7. Startup configuration audit

On every boot the application audits its own configuration and lists problems
at the top of every dashboard page (administrators only) and in
`GET /api/health` under `startup_warnings`:

| Finding | Why it matters |
| --- | --- |
| `SECRET_KEY` missing, or shorter than 32 characters | Sessions would be signed with an ephemeral key and invalidated on restart |
| `COOKIE_SECURE=false` while `APP_ENV=production` | Session cookies could travel over plain HTTP; terminate TLS and set it to `true` |
| `instance/initial-admin-password.txt` still present | A generated bootstrap password has not been rotated |
| `ADMIN_PASSWORD` is a well-known placeholder | The account would be trivially guessable |

These are warnings rather than fatal errors: the service still starts so an
operator can sign in and fix the setting, but nothing is quietly hidden.

## 8. Post-deployment checklist

1. **Sign in** and change the password (Settings → Security & access).
2. **Confirm the schedule** (Settings → Schedule & content): five or three
   deliveries, times in CAT.
3. **Confirm recipients**: email `bdarlingtone@gmail.com`,
   WhatsApp `265994455265`.
4. **Verify both channels** with the test buttons; check delivery records.
5. **Collect once** (Overview → Collect) and confirm articles appear.
6. **Send a briefing** manually and open the email and WhatsApp message.
7. **Pause/resume** automation to confirm the control works.
8. **Add an uptime monitor** on `/healthz` with alerting.
9. **Schedule backups** (§10).
10. **Rotate** `ADMIN_PASSWORD` out of the environment once you have changed it
    in the dashboard, if your platform allows.

---

## 9. Required credentials — summary

| Variable | Where to get it | Needed for |
|---|---|---|
| `SECRET_KEY` | `secrets.token_urlsafe(64)` | sessions, CSRF (always) |
| `ADMIN_PASSWORD` | your choice, 10+ chars | first sign-in |
| `SMTP_*` / `SENDGRID_API_KEY` | Gmail App Password, SendGrid, Brevo… | email delivery |
| `EMAIL_FROM_ADDRESS` | verified sender | email delivery |
| `WHATSAPP_PHONE_NUMBER_ID` | Meta app → WhatsApp → API Setup | WhatsApp |
| `WHATSAPP_ACCESS_TOKEN` | Meta system user token | WhatsApp |
| `WHATSAPP_TEMPLATE_NAME` | Meta template approval | WhatsApp outside the 24h window |
| `AI_API_KEY` etc. | provider console | richer summaries (optional) |

---

## 10. External scheduler (no in-process scheduler)

Set `ENABLE_SCHEDULER=false`, create a token in **Settings → Automation API**,
and call the endpoint every minute:

```bash
curl -fsS -X POST https://your-host/api/v1/trigger/slot \
  -H "Authorization: Bearer $WHN_TOKEN"
```

* `slot` runs any due slot and is idempotent — overlapping calls cannot
  double-send.
* `collect` and `deliver` are also available for separate schedules.
* Cron example (`crontab -e`):

  ```cron
  * * * * * curl -fsS -X POST https://your-host/api/v1/trigger/slot -H "Authorization: Bearer $WHN_TOKEN" >/dev/null
  ```

Platform schedulers (Render cron jobs, GitHub Actions `schedule`,
Railway cron) work identically.

---

## 11. Backups and retention

```bash
python scripts/backup_db.py --keep 30 --verify
```

* SQLite backups use the online backup API and are integrity-checked, then
  zipped with a manifest into `instance/backups/`.
* PostgreSQL backups use `pg_dump --format=custom`.
* Run daily via cron or a platform job; copy archives off-host.

Restore:

```bash
# SQLite
unzip -o instance/backups/whn-sqlite-YYYYmmdd-HHMMSS.zip database.sqlite -d /tmp/restore
cp /tmp/restore/database.sqlite instance/whn.db   # stop the service first

# PostgreSQL
pg_restore --clean --no-owner -d "$DATABASE_URL" database.pgcustom
```

Article, job and delivery retention defaults to 180 days and is enforced by the
nightly cleanup job (`RETENTION_DAYS`). Briefings and their delivery records
are retained for audit until pruned.

---

## 12. Upgrades

1. Back up the database.
2. Deploy the new code (schema changes use additive `create_all`; no
   destructive migrations).
3. Watch `/healthz` and the dashboard execution log.
4. Re-run `scripts/verify_delivery.py` if provider configuration changed.

---

## 13. Cost and rate expectations

* 44 feeds polled hourly ≈ 1,000 HTTP requests/day.
* Five briefings/day with ~8 stories = 40 enrichment fetches/day.
* AI usage: roughly 8 short completions per briefing — cents per day with a
  small model.
* Email: ~150 messages/month. WhatsApp: per-message pricing applies per Meta's
  rate card for your region; the first 1,000 service conversations per month
  are free for many categories.
