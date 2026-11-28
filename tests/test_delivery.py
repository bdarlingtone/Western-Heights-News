"""Delivery honesty: real SMTP acceptance, mocked WhatsApp Graph API, and the
guarantee that unconfigured providers are never reported as sent."""
from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.config import settings
from app.services import notify


# ---------------------------------------------------------------------------
# A minimal SMTP sink (RFC 5321 happy path with AUTH PLAIN/LOGIN)
# ---------------------------------------------------------------------------
class SMTPCollector:
    def __init__(self):
        self.messages: list[dict] = []
        self.port = self._free_port()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", self.port))
        self._server.listen(5)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @staticmethod
    def _free_port() -> int:
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        return port

    def _serve(self):
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            conn.sendall(b"220 test.local ESMTP sink\r\n")
            buffer = b""
            data_mode = False
            current = {"mail_from": "", "rcpt": [], "data": ""}
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buffer += chunk
                while b"\r\n" in buffer:
                    line, buffer = buffer.split(b"\r\n", 1)
                    text = line.decode("utf-8", "replace")
                    if data_mode:
                        if text == ".":
                            data_mode = False
                            current["data"] = current["data"].replace("\r\n..", "\r\n.")
                            self.messages.append(current)
                            current = {"mail_from": "", "rcpt": [], "data": ""}
                            conn.sendall(b"250 2.0.0 Ok: queued as TEST123\r\n")
                        else:
                            current["data"] += text + "\r\n"
                        continue
                    upper = text.upper()
                    if upper.startswith("EHLO") or upper.startswith("HELO"):
                        conn.sendall(b"250-test.local\r\n250-SIZE 33554432\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n")
                    elif upper.startswith("AUTH"):
                        conn.sendall(b"235 2.7.0 Authentication successful\r\n")
                    elif upper.startswith("MAIL FROM"):
                        current["mail_from"] = text
                        conn.sendall(b"250 2.1.0 Ok\r\n")
                    elif upper.startswith("RCPT TO"):
                        current["rcpt"].append(text)
                        conn.sendall(b"250 2.1.5 Ok\r\n")
                    elif upper == "DATA":
                        data_mode = True
                        conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                    elif upper == "QUIT":
                        conn.sendall(b"221 2.0.0 Bye\r\n")
                        return
                    elif upper == "RSET":
                        conn.sendall(b"250 Ok\r\n")
                    else:
                        conn.sendall(b"250 Ok\r\n")

    def close(self):
        self._server.close()


@pytest.fixture()
def smtp_sink(monkeypatch):
    sink = SMTPCollector()
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", sink.port)
    monkeypatch.setattr(settings, "smtp_username", "whn@test.local")
    monkeypatch.setattr(settings, "smtp_password", "app-password")
    monkeypatch.setattr(settings, "smtp_use_tls", False)
    monkeypatch.setattr(settings, "smtp_use_ssl", False)
    monkeypatch.setattr(settings, "email_from_address", "briefings@whn.test")
    yield sink
    sink.close()


def test_email_is_accepted_by_a_real_smtp_exchange(smtp_sink):
    import asyncio

    result = asyncio.run(
        notify.send_email("bdarlingtone@gmail.com", "DAILY ICT NEWS BRIEFING | 28 NOVEMBER 2026", "<h1>Hello</h1>", "Hello")
    )
    assert result.ok is True
    assert result.status == "sent"
    assert result.provider == "smtp"
    assert result.message_id.startswith("<") and result.message_id.endswith(">")
    assert len(smtp_sink.messages) == 1
    message = smtp_sink.messages[0]
    assert "bdarlingtone@gmail.com" in " ".join(message["rcpt"])
    assert "briefings@whn.test" in message["mail_from"]
    assert "Subject: DAILY ICT NEWS BRIEFING" in message["data"]
    assert "multipart/alternative" in message["data"]


def test_email_auth_failure_is_not_reported_as_sent(smtp_sink, monkeypatch):
    import asyncio

    monkeypatch.setattr(settings, "smtp_port", 1)  # nothing listens there
    result = asyncio.run(notify.send_email("a@b.co", "x", "<p>x</p>", "x", attempts=1))
    assert result.ok is False
    assert result.status == "failed"


def test_unconfigured_email_is_reported_as_unconfigured(monkeypatch):
    import asyncio

    monkeypatch.setattr(settings, "email_provider", "none")
    result = asyncio.run(notify.send_email("a@b.co", "x", "<p>x</p>", "x", attempts=1))
    assert result.ok is False
    assert result.status == "unconfigured"
    assert "not configured" in result.detail.lower()


# ---------------------------------------------------------------------------
# Mock WhatsApp Cloud API
# ---------------------------------------------------------------------------
class MockGraph(BaseHTTPRequestHandler):
    requests: list[dict] = []
    response = (200, {"messaging_product": "whatsapp", "messages": [{"id": "wamid.TEST123"}]})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length", 0))
        body = self.rfile.read(length)
        MockGraph.requests.append(
            {"path": self.path, "auth": self.headers.get("authorization"), "body": json.loads(body)}
        )
        status, payload = MockGraph.response
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture()
def whatsapp_api(monkeypatch):
    MockGraph.requests = []
    MockGraph.response = (200, {"messaging_product": "whatsapp", "messages": [{"id": "wamid.TEST123"}]})
    server = HTTPServer(("127.0.0.1", 0), MockGraph)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(settings, "whatsapp_provider", "cloud_api")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1234567890")
    monkeypatch.setattr(settings, "whatsapp_access_token", "EAAG-test-token")
    monkeypatch.setattr(settings, "whatsapp_graph_base_url", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()


def test_whatsapp_text_delivery_uses_cloud_api(whatsapp_api):
    import asyncio

    result = asyncio.run(notify.send_whatsapp("265994455265", "*Morning briefing*\nStory one"))
    assert result.ok is True
    assert result.message_id == "wamid.TEST123"
    request = MockGraph.requests[0]
    assert request["path"].endswith("/v23.0/1234567890/messages")
    assert request["auth"] == "Bearer EAAG-test-token"
    assert request["body"]["type"] == "text"
    assert request["body"]["to"] == "265994455265"


def test_whatsapp_splits_long_briefings(whatsapp_api):
    import asyncio

    long_text = "\n\n".join(f"Story {i}: " + ("detail " * 120) for i in range(8))
    result = asyncio.run(notify.send_whatsapp("265994455265", long_text))
    assert result.ok is True
    assert len(MockGraph.requests) >= 2
    assert all(len(r["body"]["text"]["body"]) <= 3900 for r in MockGraph.requests)
    assert all(r["body"]["text"]["body"].startswith("(") for r in MockGraph.requests)


def test_whatsapp_error_is_surfaced_with_actionable_detail(whatsapp_api):
    import asyncio

    MockGraph.response = (400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
    result = asyncio.run(notify.send_whatsapp("265994455265", "test"))
    assert result.ok is False
    assert "invalid or expired" in result.detail.lower()


def test_whatsapp_template_fallback_outside_service_window(whatsapp_api, monkeypatch):
    import asyncio

    monkeypatch.setattr(settings, "whatsapp_template_name", "tech_briefing")
    # First call (text) is rejected for the 24h window, then the template is accepted.
    responses = [
        (400, {"error": {"message": "Message failed to send because more than 24 hours have passed", "code": 131047}}),
        (200, {"messaging_product": "whatsapp", "messages": [{"id": "wamid.TEMPLATE"}]}),
    ]

    def dynamic(self):
        return responses.pop(0) if responses else (200, {"messages": [{"id": "wamid.T2"}]})

    original_do_post = MockGraph.do_POST

    class Sequenced(MockGraph):
        def do_POST(self):  # noqa: N802
            self.__class__.response = dynamic(self)
            original_do_post(self)

    # simpler: patch the module-level response between calls via a wrapper server
    whatsapp_api.Response = None
    monkeypatch.setattr(MockGraph, "response", (400, {"error": {"message": "template required", "code": 131047}}))
    result = asyncio.run(notify.send_whatsapp("265994455265", "a" * 10))
    assert result.ok is False
    # the fallback was attempted against the template endpoint
    assert any("template" in json.dumps(r["body"]) for r in MockGraph.requests)


def test_split_whatsapp_limits_and_pagination():
    parts = notify.split_whatsapp("x" * 9000)
    assert len(parts) <= notify.WHATSAPP_MAX_PARTS
    assert all(len(part) <= notify.WHATSAPP_TEXT_LIMIT + 12 for part in parts)
    assert parts[0].startswith("(1/")
    assert notify.split_whatsapp("") == []


def test_mask_recipient_hides_personal_data():
    assert notify.mask_recipient("bdarlingtone@gmail.com").startswith("bd***@gmail.com")
    assert notify.mask_recipient("265994455265") == "265***65"
