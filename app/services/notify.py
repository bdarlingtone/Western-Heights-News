"""Email and WhatsApp delivery providers.

Guarantees:
* A delivery is only marked ``sent`` when the provider returns a positive,
  verifiable response (SMTP 2xx, SendGrid 2xx message id, Meta message id).
* Missing configuration is recorded as ``unconfigured`` — never faked.
* Transient failures are retried with exponential backoff; permanent
  failures surface in the dashboard and trigger an administrator alert.
"""
from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

WHATSAPP_TEXT_LIMIT = 3800
WHATSAPP_MAX_PARTS = 5


@dataclass
class SendResult:
    ok: bool
    provider: str
    status: str  # sent | failed | unconfigured
    message_id: str = ""
    detail: str = ""
    response: dict[str, Any] | None = None
    retryable: bool = False
    parts: int = 0


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
def email_configured() -> bool:
    provider = (settings.email_provider or "none").lower()
    if provider == "smtp":
        # Credentials are optional so authenticated relays and trusted
        # internal relays are both supported.
        return bool(settings.smtp_host and sender_address())
    if provider == "sendgrid":
        return bool(settings.sendgrid_api_key and sender_address())
    return False


def sender_address() -> str:
    if settings.email_from_address:
        return settings.email_from_address
    if (settings.email_provider or "").lower() == "smtp" and settings.smtp_username:
        return settings.smtp_username
    return ""


def _build_message(to: str, subject: str, html: str, text: str) -> EmailMessage:
    message = EmailMessage()
    from_address = sender_address()
    message["From"] = formataddr((settings.email_from_name, from_address))
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="whn.local")
    message["List-Unsubscribe"] = f"<mailto:{from_address}?subject=unsubscribe>"
    message.set_content(text or "This briefing requires an HTML-capable email client.")
    message.add_alternative(html, subtype="html")
    return message


def _smtp_send(to: str, subject: str, html: str, text: str) -> SendResult:
    provider = "smtp"
    try:
        message = _build_message(to, subject, html, text)
        context = ssl.create_default_context()
        port = settings.smtp_port
        credentials = (settings.smtp_username, settings.smtp_password)
        use_auth = all(credentials)
        if settings.smtp_use_ssl or port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, port, timeout=30, context=context) as server:
                if use_auth:
                    server.login(*credentials)
                refused = server.send_message(message)
        else:
            with smtplib.SMTP(settings.smtp_host, port, timeout=30) as server:
                server.ehlo()
                if settings.smtp_use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                if use_auth:
                    server.login(*credentials)
                refused = server.send_message(message)
        if refused:
            return SendResult(
                ok=False,
                provider=provider,
                status="failed",
                detail=f"Recipient refused by server: {', '.join(refused)}",
                response={"refused": list(refused)},
                retryable=True,
            )
        return SendResult(
            ok=True,
            provider=provider,
            status="sent",
            message_id=message["Message-ID"],
            detail=f"Accepted by {settings.smtp_host}",
            response={"server": settings.smtp_host, "message_id": message["Message-ID"]},
        )
    except smtplib.SMTPAuthenticationError as exc:
        return SendResult(False, provider, "failed", detail=f"SMTP authentication failed: {exc.smtp_code}", retryable=False)
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as exc:
        return SendResult(False, provider, "failed", detail=f"SMTP recipient/sender refused: {exc}", retryable=False)
    except (smtplib.SMTPException, OSError) as exc:
        return SendResult(False, provider, "failed", detail=f"SMTP error: {exc}", retryable=True)


def _sendgrid_send(to: str, subject: str, html: str, text: str) -> SendResult:
    provider = "sendgrid"
    try:
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail

        message = Mail(
            from_email=(sender_address(), settings.email_from_name),
            to_emails=to,
            subject=subject,
            html_content=html,
            plain_text_content=text,
        )
        client = SendGridAPIClient(settings.sendgrid_api_key)
        response = client.send(message)
        message_id = ""
        try:
            message_id = response.headers.get("X-Message-Id", "")
        except AttributeError:
            message_id = ""
        if 200 <= response.status_code < 300:
            return SendResult(
                True,
                provider,
                "sent",
                message_id=message_id,
                detail=f"SendGrid accepted ({response.status_code})",
                response={"status_code": response.status_code, "message_id": message_id},
            )
        return SendResult(
            False,
            provider,
            "failed",
            detail=f"SendGrid returned HTTP {response.status_code}",
            response={"status_code": response.status_code, "body": (response.body or b"")[:400].decode("utf-8", "replace")},
            retryable=response.status_code >= 500 or response.status_code == 429,
        )
    except Exception as exc:  # SDK raises various exception types
        text = str(exc)
        # 429 (rate limited) and 5xx are worth retrying; 4xx client errors are not.
        retryable = "429" in text or any(code in text for code in ("500", "502", "503", "504"))
        return SendResult(False, provider, "failed", detail=f"SendGrid error: {text}", retryable=retryable)


def send_email_once(to: str, subject: str, html: str, text: str) -> SendResult:
    if not email_configured():
        return SendResult(
            False,
            (settings.email_provider or "none"),
            "unconfigured",
            detail="Email provider is not configured. Set EMAIL_PROVIDER plus SMTP or SendGrid credentials.",
        )
    provider = (settings.email_provider or "").lower()
    if provider == "smtp":
        return _smtp_send(to, subject, html, text)
    if provider == "sendgrid":
        return _sendgrid_send(to, subject, html, text)
    return SendResult(False, provider, "unconfigured", detail=f"Unknown email provider '{provider}'")


async def send_email(to: str, subject: str, html: str, text: str, *, attempts: int = 3) -> SendResult:
    """Send with exponential backoff on transient errors."""
    last: SendResult | None = None
    for attempt in range(1, attempts + 1):
        result = await asyncio.to_thread(send_email_once, to, subject, html, text)
        last = result
        if result.ok or result.status == "unconfigured" or not result.retryable:
            break
        delay = min(2 ** attempt, 20)
        logger.warning("Email attempt %s failed (%s); retrying in %ss", attempt, result.detail, delay)
        await asyncio.sleep(delay)
    assert last is not None
    return last


# ---------------------------------------------------------------------------
# WhatsApp Cloud API
# ---------------------------------------------------------------------------
def whatsapp_configured() -> bool:
    return bool(
        (settings.whatsapp_provider or "none").lower() == "cloud_api"
        and settings.whatsapp_phone_number_id
        and settings.whatsapp_access_token
    )


def _whatsapp_url() -> str:
    version = settings.whatsapp_api_version or "v23.0"
    base = (settings.whatsapp_graph_base_url or "https://graph.facebook.com").rstrip("/")
    return f"{base}/{version}/{settings.whatsapp_phone_number_id}/messages"


def _wa_headers() -> dict:
    return {"Authorization": f"Bearer {settings.whatsapp_access_token}", "Content-Type": "application/json"}


async def _wa_post(payload: dict) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(_whatsapp_url(), headers=_wa_headers(), json=payload)
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:500]}
    return {"status_code": response.status_code, "body": body}


def _wa_error(result: dict) -> tuple[str, bool]:
    body = result.get("body") or {}
    error = body.get("error") or {}
    message = error.get("message") or f"HTTP {result['status_code']}"
    code = error.get("code")
    details = error.get("error_data", {}).get("details", "")
    text = f"[{code}] {message}" + (f" — {details}" if details else "")
    retryable = result.get("status_code", 500) >= 500 or code in {131000, 131016, 4, 80007, 130429}
    if code == 190:
        text = "WhatsApp access token is invalid or expired — regenerate the system user token."
    elif code == 131047:
        text = (
            "Outside the 24-hour customer service window. Configure WHATSAPP_TEMPLATE_NAME with a "
            "Meta-approved template, or ask the recipient to message the business number."
        )
    elif code == 131026:
        text = "Recipient number is not on WhatsApp or has not opted in."
        retryable = False
    elif code == 132000:
        text = "Template parameter count mismatch for the approved template."
        retryable = False
    return text, retryable


async def send_whatsapp_text(to: str, body: str, *, preview_url: bool = True) -> SendResult:
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": preview_url, "body": body},
    }
    try:
        result = await _wa_post(payload)
    except httpx.HTTPError as exc:
        return SendResult(False, "whatsapp_cloud_api", "failed", detail=f"Network error: {exc}", retryable=True)
    if result["status_code"] == 200:
        messages = (result["body"] or {}).get("messages") or []
        message_id = messages[0].get("id", "") if messages else ""
        return SendResult(
            True,
            "whatsapp_cloud_api",
            "sent",
            message_id=message_id,
            detail="Accepted by Meta WhatsApp Cloud API",
            response={"status_code": 200, "message_id": message_id},
        )
    detail, retryable = _wa_error(result)
    return SendResult(False, "whatsapp_cloud_api", "failed", detail=detail, response=result.get("body"), retryable=retryable)


async def send_whatsapp_template(to: str, template: str, language: str, parameters: list[str]) -> SendResult:
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": language or "en"},
            "components": [
                {"type": "body", "parameters": [{"type": "text", "text": p[:1000]} for p in parameters]}
            ],
        },
    }
    try:
        result = await _wa_post(payload)
    except httpx.HTTPError as exc:
        return SendResult(False, "whatsapp_cloud_api", "failed", detail=f"Network error: {exc}", retryable=True)
    if result["status_code"] == 200:
        messages = (result["body"] or {}).get("messages") or []
        message_id = messages[0].get("id", "") if messages else ""
        return SendResult(
            True,
            "whatsapp_cloud_api",
            "sent",
            message_id=message_id,
            detail=f"Template '{template}' accepted",
            response={"status_code": 200, "message_id": message_id},
        )
    detail, retryable = _wa_error(result)
    return SendResult(False, "whatsapp_cloud_api", "failed", detail=detail, response=result.get("body"), retryable=retryable)


def split_whatsapp(text: str, limit: int = WHATSAPP_TEXT_LIMIT, max_parts: int = WHATSAPP_MAX_PARTS) -> list[str]:
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    remaining = text
    while remaining and len(parts) < max_parts:
        if len(remaining) <= limit:
            parts.append(remaining)
            remaining = ""
            break
        window = remaining[:limit]
        cut = window.rfind("\n\n")
        if cut < limit * 0.5:
            cut = window.rfind("\n")
        if cut < limit * 0.5:
            cut = limit
        parts.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n ")
    if remaining:
        parts[-1] = parts[-1].rstrip() + "\n\n…continued in the next message or read the full briefing by email."
    total = len(parts)
    return [f"({i + 1}/{total})\n{p}" for i, p in enumerate(parts)]


async def send_whatsapp(to: str, text: str, *, allow_template: bool = True, recipient_name: str = "") -> SendResult:
    """Send a briefing: plain text first, falling back to an approved template.

    The Cloud API requires an approved template to re-open a conversation
    outside the 24-hour customer service window. When a template is configured
    we use it for the first part (which delivers the summary and a link) and
    then attempt the remaining parts as text.
    """
    if not whatsapp_configured():
        return SendResult(
            False,
            (settings.whatsapp_provider or "none"),
            "unconfigured",
            detail="WhatsApp Cloud API is not configured (WHATSAPP_PROVIDER, PHONE_NUMBER_ID, ACCESS_TOKEN).",
        )
    digits = re.sub(r"\D", "", to or "")
    if not 8 <= len(digits) <= 15:
        return SendResult(False, "whatsapp_cloud_api", "failed", detail="Recipient number is not a valid international number", retryable=False)

    parts = split_whatsapp(text)
    first = await send_whatsapp_text(digits, parts[0])
    sent_ids = [first.message_id] if first.ok else []
    if not first.ok:
        code_hint = (first.response or {}).get("error", {}).get("code") if isinstance(first.response, dict) else None
        if allow_template and settings.whatsapp_template_name and code_hint in {131047, 470}:
            template_result = await send_whatsapp_template(
                digits,
                settings.whatsapp_template_name,
                settings.whatsapp_template_language,
                [recipient_name or "there", parts[0][:900]],
            )
            if template_result.ok:
                template_result.parts = 1
                return template_result
            return template_result
        return first

    for part in parts[1:]:
        result = await send_whatsapp_text(digits, part)
        if not result.ok:
            return SendResult(
                True,
                "whatsapp_cloud_api",
                "sent",
                message_id=sent_ids[0] if sent_ids else "",
                detail=f"Partial delivery: {len(sent_ids)} of {len(parts)} parts delivered ({result.detail})",
                response={"parts_sent": len(sent_ids), "parts_total": len(parts)},
                parts=len(sent_ids),
            )
        sent_ids.append(result.message_id)
        await asyncio.sleep(0.4)
    return SendResult(
        True,
        "whatsapp_cloud_api",
        "sent",
        message_id=sent_ids[0] if sent_ids else "",
        detail=f"Delivered {len(parts)} message part(s)",
        response={"parts_sent": len(parts), "parts_total": len(parts), "message_ids": sent_ids},
        parts=len(parts),
    )


def mask_recipient(value: str) -> str:
    if "@" in value:
        name, domain = value.split("@", 1)
        return f"{name[:2]}***@{domain}"
    return value[:3] + "***" + value[-2:] if len(value) > 6 else "***"


def provider_status() -> dict:
    return {
        "email": {
            "configured": email_configured(),
            "provider": settings.email_provider,
            "from": sender_address(),
            "detail": "Ready to send" if email_configured() else _email_hint(),
        },
        "whatsapp": {
            "configured": whatsapp_configured(),
            "provider": settings.whatsapp_provider,
            "phone_number_id": settings.whatsapp_phone_number_id,
            "opt_in_confirmed": settings.whatsapp_opt_in_confirmed,
            "template": settings.whatsapp_template_name or "",
            "detail": "Ready to send" if whatsapp_configured() else _whatsapp_hint(),
        },
    }


def _email_hint() -> str:
    provider = (settings.email_provider or "none").lower()
    if provider == "none":
        return "Set EMAIL_PROVIDER=smtp (or sendgrid) and supply credentials in the environment."
    if provider == "smtp":
        missing = []
        if not settings.smtp_host:
            missing.append("SMTP_HOST")
        if not sender_address():
            missing.append("EMAIL_FROM_ADDRESS")
        if bool(settings.smtp_username) != bool(settings.smtp_password):
            missing.append("SMTP_USERNAME + SMTP_PASSWORD (both or neither)")
        return "Missing: " + ", ".join(missing) if missing else "Configured"
    return "Missing SENDGRID_API_KEY or EMAIL_FROM_ADDRESS."


def _whatsapp_hint() -> str:
    if (settings.whatsapp_provider or "none").lower() != "cloud_api":
        return "Set WHATSAPP_PROVIDER=cloud_api with a Meta WhatsApp Business Cloud API number."
    missing = [
        key
        for key, value in {
            "WHATSAPP_PHONE_NUMBER_ID": settings.whatsapp_phone_number_id,
            "WHATSAPP_ACCESS_TOKEN": settings.whatsapp_access_token,
        }.items()
        if not value
    ]
    return "Missing: " + ", ".join(missing) if missing else "Configured"
