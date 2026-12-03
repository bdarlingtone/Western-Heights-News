#!/usr/bin/env python3
"""Verify that every configured provider actually works.

Run this after configuring environment variables and before relying on the
scheduler. It performs a real send when credentials are present, prints the
verbatim provider response, and exits non-zero if any *configured* channel
fails. Unconfigured channels are reported as such (never as success).

    python scripts/verify_delivery.py --email you@example.com --whatsapp 265994455265
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.services import notify  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="Verify email and WhatsApp delivery end to end")
    parser.add_argument("--email", default=settings.default_email_recipient, help="email test recipient")
    parser.add_argument("--whatsapp", default=settings.default_whatsapp_recipient, help="WhatsApp test recipient")
    parser.add_argument("--skip-email", action="store_true")
    parser.add_argument("--skip-whatsapp", action="store_true")
    args = parser.parse_args()

    failures = 0
    print("=" * 72)
    print(f"{settings.app_name} — delivery verification")
    print(f"timezone: {settings.site_timezone}   environment: {settings.app_env}")
    print("=" * 72)

    if not args.skip_email:
        print("\n[email]")
        if not notify.email_configured():
            print(f"  NOT CONFIGURED — {notify.provider_status()['email']['detail']}")
            print("  Resolve the variables above, then re-run.")
            failures += 1
        else:
            html = (
                "<div style='font-family:system-ui;padding:24px'>"
                "<h2 style='color:#0f766e'>Delivery verification</h2>"
                "<p>This message confirms the Western Heights News email channel is live.</p>"
                f"<p style='color:#64748b;font-size:13px'>Provider: {settings.email_provider}</p></div>"
            )
            result = await notify.send_email(
                args.email, "Western Heights News | Delivery verification", html, "Delivery verification — email channel is live."
            )
            print(f"  provider: {result.provider}")
            print(f"  status:   {result.status}")
            print(f"  message:  {result.message_id or '—'}")
            print(f"  detail:   {result.detail}")
            if result.response:
                print(f"  response: {result.response}")
            if not result.ok:
                failures += 1

    if not args.skip_whatsapp:
        print("\n[whatsapp]")
        status = notify.provider_status()["whatsapp"]
        if not notify.whatsapp_configured():
            print(f"  NOT CONFIGURED — {status['detail']}")
            failures += 1
        elif not settings.whatsapp_opt_in_confirmed:
            print("  BLOCKED — recipient opt-in is not confirmed (WHATSAPP_OPT_IN_CONFIRMED=false).")
            print("  Confirm opt-in with the recipient, then set the variable to true.")
            failures += 1
        else:
            text = (
                "*Western Heights News* — delivery verification\n\n"
                "This message confirms the WhatsApp Cloud API channel is live. "
                "Scheduled intelligence briefings will arrive in this format."
            )
            result = await notify.send_whatsapp(args.whatsapp, text, recipient_name="Darlingtone")
            print(f"  provider: {result.provider}")
            print(f"  status:   {result.status}")
            print(f"  message:  {result.message_id or '—'}")
            print(f"  detail:   {result.detail}")
            if result.response:
                print(f"  response: {result.response}")
            if not result.ok:
                failures += 1

    print("\n" + "-" * 72)
    if failures:
        print(f"{failures} channel(s) need attention. Delivery is NOT fully operational.")
        return 1
    print("All checked channels accepted the message. Delivery is operational.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
